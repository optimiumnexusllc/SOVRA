"""SOVRA Core — API de la plateforme et console web.

/api/*  : console (config, statut, métriques, assistants, connaissance, décisions, risque, usage)
/v1/*   : API OpenAI-compatible (modèles sovra-knowledge et sovra-agent-*), appelée par CORTEX
/       : console web (SPA)
"""
import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import time
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import PlainTextResponse, FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import yaml

from . import agents, audit, auth, compliance, federation, groupe, mcp, monitor, notifications, quality, rag, scoring, settings, tools
from .missions import Missions
from .cases import QUALIFICATIONS, CaseError, Cases
from .decisions import DecisionError, Decisions
from . import studio as studio_mod
from .augur.features import InvalidInput
from .augur.registry import NOMS as MODELES_AUGUR, Registry as ModelRegistry, RegistryError
from .surveillance import Surveillance
from .vault import load_connector_secrets
from .connectors import Registry
from .connectors.core import CAPABILITIES, ConnectorError
from .llm import make_llm
from .rag import Codex
from .store import make_store, new_id

STATE = {}


def durcir_processus():
    """Pas de vidage mémoire (core dump) et processus non « traçable » par un autre utilisateur : la mémoire de
    SOVRA Core (données en cours, clés en mode openbao) ne s'obtient pas par ces voies (root garde CAP_SYS_PTRACE)."""
    import resource
    try:
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        import ctypes
        ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)  # PR_SET_DUMPABLE = 0
        return True
    except Exception:
        return False


async def _cles_filiales():
    """Groupe : clés de chiffrement des filiales servies ici (OpenBao Transit ou fichiers) et exigence."""
    from . import coffre
    if not groupe.actif():
        return
    durcir_processus()
    if settings.CLES_EXIGEES and groupe.config().get("chiffrement", True):
        coffre.COFFRE.exigees = set(groupe.locales())
    if settings.CLES_SOURCE == "transit":  # aucune clé dans SOVRA Core : opérations déléguées au coffre
        coffre.COFFRE = coffre.CoffreTransit(os.environ.get("COFFRE_ADRESSES") or os.environ.get("VAULT_ADDR", ""),
                                             os.environ.get("CORE_VAULT_TOKEN", ""),
                                             groupe.locales())
        if settings.CLES_EXIGEES and groupe.config().get("chiffrement", True):
            coffre.COFFRE.exigees = set(groupe.locales())
        return
    if settings.CLES_SOURCE == "openbao":
        ok, err = await coffre.COFFRE.charger_openbao(os.environ.get("VAULT_ADDR", ""),
                                                      os.environ.get("CORE_VAULT_TOKEN", ""), groupe.locales())
        if err:
            logging.getLogger("sovra.coffre").error("clés de filiale indisponibles (écriture refusée pour ces filiales) : %s", err)


@asynccontextmanager
async def lifespan(app):
    store, llm = make_store(), make_llm()
    await store.init()
    codex = Codex(store, llm)
    await load_connector_secrets(os.environ.get("VAULT_ADDR", ""), os.environ.get("CORE_VAULT_TOKEN", ""))
    await _cles_filiales()
    bank = (yaml.safe_load(settings.CONNECTORS_FILE.read_text()) if settings.CONNECTORS_FILE.exists() else {}) or {}
    if settings.DEMO:  # réplique FLEXCUBE fictive : montre reconnaissance → recette → mise en service en démonstration
        from .connectors import demo_replica
        path = demo_replica.build(os.environ.get("SOVRA_DEMO_REPLICA", "/tmp/sovra-demo/flexcube.db"))
        fx = bank.setdefault("connecteurs", {}).setdefault("flexcube", {})
        fx.setdefault("modes", {}).setdefault("sql", {})["connexion"] = {"dialecte": "sqlite", "base": path}
        fx.setdefault("kit", {})["essai"] = {"client_id": "000001", "compte_id": "0010000001" + "01"}
    tools.REGISTRY = Registry(store, bank_cfg=bank, demo=settings.DEMO)
    from .connectors.mise_en_service import MiseEnService
    from .connectors.rapprochement import Rapprochement
    STATE["mes"] = MiseEnService(store, tools.REGISTRY)
    await STATE["mes"].load()
    STATE["rappro"] = Rapprochement(store, tools.REGISTRY)
    if settings.DEMO and not await store.get_object("rapprochement_config", "wave"):
        await STATE["rappro"].save_config({"id": "wave", "operateur": "wave", "banque": "amplitude",
                                           "compte_miroir": "MIROIR-WAVE", "tolerance_jours": 1},
                                          {"name": "Démonstration"})
    scoring.REGISTRY = ModelRegistry(settings.AUGUR_REGISTRY_URL, settings.AUGUR_REFRESH_S,
                                     autoriser_synthetique=settings.DEMO)
    await scoring.REGISTRY.refresh()
    scoring.REGISTRY.start()
    sv_cfg = bank.get("surveillance") or {}
    cases = Cases(store, sv_cfg.get("dossiers"), seuil_eleve=(sv_cfg.get("seuils") or {}).get("proposition", 0.75))
    STATE["surveillance"] = Surveillance(store, tools.REGISTRY, sv_cfg, demo=settings.DEMO, cases=cases)
    STATE["cases"] = cases
    runner = agents.Runner(llm, codex, store)
    STATE.update(store=store, llm=llm, codex=codex, runner=runner,
                 missions=Missions(store, runner, on_finish=cases.on_mission_end), started=time.time())
    dec_cfg = (yaml.safe_load(settings.DECISIONS_FILE.read_text()) if settings.DECISIONS_FILE.exists() else {}) or {}
    decisions = Decisions(store, dec_cfg, demo=settings.DEMO)
    STATE["decisions"] = decisions

    async def promotion_hook(phase, a):  # bascule du registre AVANT la décision finale
        if phase == "avant":
            p = a["payload"]
            if a["status"] == "approuvee":
                await scoring.REGISTRY.promote(p["type"], p["version"], a["decided_by"])
            else:
                await scoring.REGISTRY.reject(p["type"], p["version"], a["decided_by"])

    async def case_hook(phase, a):
        if phase == "apres":
            await cases.on_decision(a)

    async def mission_hook(phase, a):
        if phase == "apres":
            await STATE["missions"].on_decision(a)
    STATE["studio"] = studio_mod.Studio(store, runner, decisions)
    from .modeles_mission import ModelesMission
    STATE["modeles_mission"] = ModelesMission(store, STATE["missions"])
    STATE["missions"].catalog = STATE["modeles_mission"].published
    from .packs import Packs
    from .profil import Profil
    from . import packs as packs_mod
    STATE["profil"] = Profil(store, decisions, lambda: {k for pid in packs_mod.available()
                                                        for k in (packs_mod.load(pid).get("parametres_prudentiels") or {})})
    try:
        await STATE["profil"].apply_at_startup()
    except ValueError as e:  # profil incohérent avec un decisions.yaml modifié : on garde la matrice du fichier
        logging.getLogger("sovra").error("profil réglementaire non appliqué : %s", e)
    STATE["packs"] = Packs(store, codex, STATE["studio"], STATE["modeles_mission"], STATE["profil"])
    notifications.STORE = store
    from . import mcp_client as _mcp
    _mcp.STORE = store
    audit.JOURNAL = audit.Journal(store, audit.Signer(settings.AUDIT_SIGNING_KEY or None),
                                  trusted=settings.AUDIT_TRUSTED_KEYS, seal_file=settings.AUDIT_SEAL_FILE or None,
                                  demo=settings.DEMO)
    if audit.JOURNAL.signer.ephemere and not settings.DEMO:
        logging.getLogger("sovra.audit").warning(
            "AUDIT_SIGNING_KEY absente : clé de scellement éphémère (sceaux invérifiables après redémarrage)")

    async def publication_hook(phase, a):
        if phase == "apres":
            await STATE["studio"].on_decision(a)
    async def pack_hook(phase, a):
        if phase == "apres":
            await STATE["packs"].on_decision(a)

    async def connector_hook(phase, a):
        if phase == "apres":
            await STATE["mes"].on_decision(a)

    async def validation_hook(phase, a):
        if phase == "apres":
            await STATE["packs"].on_validation(a)

    async def profil_hook(phase, a):
        if phase == "apres":
            await STATE["profil"].on_decision(a)
            if a["status"] == "approuvee":  # pays et seuils changent le contenu des fiches installées
                for pid in packs_mod.available():
                    await STATE["packs"].refresh(pid, STATE["packs"]._user(pid, a))

    async def mcp_hook(phase, a):
        if phase == "apres":
            from . import mcp_client
            await mcp_client.on_decision(a)

    async def mission_model_hook(phase, a):
        if phase == "apres":
            await STATE["modeles_mission"].on_decision(a)

    async def restore_hook(phase, a):
        if phase == "apres":
            await STATE["codex"].on_decision(a)
    from .chaines import Chaines
    STATE["chaines"] = Chaines(store, llm, bank.get("chaines"), demo=settings.DEMO, decisions=decisions)
    from .tresorerie import Tresorerie
    STATE["tresorerie"] = STATE["chaines"].tresorerie = Tresorerie(bank.get("tresorerie"))
    from .controle_comptable import ControleComptable
    from .controle_comptable import CONFIG_DEMO as _CONTROLE_DEMO
    STATE["controle"] = STATE["chaines"].controle = ControleComptable(
        bank.get("controle_comptable") if bank.get("controle_comptable") is not None else
        (_CONTROLE_DEMO if settings.DEMO else None))
    from .etats import Etats
    from . import courriels as courriels_mod
    STATE["chaines"].courriels_cfg = courriels_mod.valider_config(
        bank.get("courriels") if bank.get("courriels") is not None else (courriels_mod.CONFIG_DEMO if settings.DEMO else {}))
    STATE["etats"] = STATE["chaines"].etats = Etats(bank.get("etats_reglementaires"), demo=settings.DEMO,
                                                    normes=_normes_etats)
    from .creances import Creances
    STATE["creances"] = STATE["chaines"].creances = Creances(bank.get("creances"))
    STATE["chaines"].zone_de = _zone_de
    from .liquidite import Liquidite
    from .liquidite import config_demo as _liquidite_demo
    STATE["liquidite"] = STATE["chaines"].liquidite = Liquidite(
        bank.get("liquidite") if bank.get("liquidite") is not None else (_liquidite_demo() if settings.DEMO else None))
    from .grands_risques import GrandsRisques
    STATE["grands_risques"] = STATE["chaines"].grands_risques = GrandsRisques(bank.get("grands_risques"))
    from .solvabilite import Solvabilite
    STATE["solvabilite"] = STATE["chaines"].solvabilite = Solvabilite(bank.get("solvabilite"))
    from .change import Change
    # démonstration UMOA : limites internes FICTIVES (aucune limite de position dans les textes repris pour l'UMOA)
    STATE["change"] = STATE["chaines"].change = Change(
        bank.get("change") if bank.get("change") is not None else
        ({"umoa": {"limite_devise": 0.10, "limite_globale": 0.30}} if settings.DEMO else None))
    from .taux import Taux, CHOCS_DEMO
    # démonstration : chocs FICTIFS du franc CFA (la table de Bâle ne le cite pas)
    STATE["taux"] = STATE["chaines"].taux = Taux(
        bank.get("taux") if bank.get("taux") is not None else ({"chocs": CHOCS_DEMO} if settings.DEMO else None))
    from .operationnel import Operationnel
    STATE["operationnel"] = STATE["chaines"].operationnel = Operationnel(bank.get("operationnel"))
    from .concentration import Concentration, LIMITES_DEMO
    # démonstration : limites internes FICTIVES (aucune limite sectorielle chiffrée dans les textes consultés)
    STATE["concentration"] = STATE["chaines"].concentration = Concentration(
        bank.get("concentration") if bank.get("concentration") is not None else
        ({"umoa": LIMITES_DEMO, "cemac": LIMITES_DEMO} if settings.DEMO else None))
    from .intrajournalier import Intrajournalier
    STATE["intrajournalier"] = STATE["chaines"].intrajournalier = Intrajournalier(bank.get("intrajournalier"))
    from .levier import Levier
    # minimum de levier : celui de la solvabilité (déjà « plus strict seulement »), pour ne jamais diverger
    STATE["levier"] = STATE["chaines"].levier = Levier(
        bank.get("levier"), {z: r["minima"].get("levier") for z, r in STATE["solvabilite"].regs.items()})
    from .coussins import Coussins, config_demo as _coussins_demo
    # minima hors coussin : ceux de la solvabilité moins le volant de conservation ; démonstration : surcharge
    # systémique et hausse contracyclique FICTIVES (aucun taux réel n'est prérempli)
    STATE["coussins"] = STATE["chaines"].coussins = Coussins(
        bank.get("coussins") if bank.get("coussins") is not None else
        (_coussins_demo(datetime.now(timezone.utc).date(), settings.DEMO_ZONE) if settings.DEMO else None),
        {z: r["minima"] for z, r in STATE["solvabilite"].regs.items()})
    # la liquidité lit la désignation systémique saisie dans les coussins (R-2018/03, art. 17)
    STATE["liquidite"].designation_de = STATE["coussins"].designation
    from .immobilisations import Immobilisations
    STATE["immobilisations"] = STATE["chaines"].immobilisations = Immobilisations(bank.get("immobilisations"))
    from .redressement import Redressement
    STATE["redressement"] = STATE["chaines"].redressement = Redressement(bank.get("redressement"))
    # désignation lue dans les coussins ; manquements calculés par les contrôles de solvabilité et de liquidité
    STATE["redressement"].periode_designation = STATE["coussins"].periode_designation
    STATE["redressement"].designation_propre = STATE["coussins"].designation_propre
    STATE["redressement"].sources_manquements = {"solvabilite": STATE["solvabilite"], "liquidite": STATE["liquidite"]}
    from .cyberincidents import Cyberincidents
    STATE["cyberincidents"] = STATE["chaines"].cyberincidents = Cyberincidents(bank.get("cyberincidents"))
    from .cybersecurite import Cybersecurite
    STATE["cybersecurite"] = STATE["chaines"].cybersecurite = Cybersecurite(bank.get("cybersecurite"))
    from .dirigeants import Dirigeants
    STATE["dirigeants"] = STATE["chaines"].dirigeants = Dirigeants(bank.get("dirigeants"))
    from .fournisseurs import Fournisseurs
    STATE["fournisseurs"] = Fournisseurs(bank.get("fournisseurs"))
    from .penalites import valider_parametres as _penal_parametres
    STATE["penalites"] = _penal_parametres({k: v for k, v in (bank.get("penalites") or {}).items() if k != "actif"})
    from .lbcft import valider_parametres as _lbcft_parametres
    STATE["lbcft_p"] = _lbcft_parametres(bank.get("lbcft"))
    STATE["lbcft_actif"] = (bank.get("lbcft") or {}).get("actif", True) is not False
    from .parties_liees import PartiesLiees
    STATE["parties_liees"] = STATE["chaines"].parties_liees = PartiesLiees(bank.get("parties_liees"))
    from . import resistance as _resistance
    (STATE["resistance_scenarios"], STATE["resistance_illustratifs"],
     STATE["resistance_actif"]) = _resistance.valider(bank.get("resistance"))

    async def chaine_hook(phase, a):
        # seules les demandes créées par le moteur des chaînes (jamais une proposition de l'IA qui imiterait le payload)
        if phase == "apres" and (a.get("payload") or {}).get("chaine_dossier") and str(a.get("assistant")).startswith("chaine:"):
            await _calendriers(STATE["chaines"])
            await STATE["chaines"].on_decision(a)
    decisions.hooks.update(octroi_credit=chaine_hook, derogation_credit=chaine_hook, reponse_reclamation=chaine_hook,
                           revue_kyc=chaine_hook, restructuration_credit=chaine_hook, geste_fidelisation=chaine_hook,
                           commande_fonds=chaine_hook, regularisation_comptable=chaine_hook,
                           depot_etat=chaine_hook, decision_creance=chaine_hook,
                           decision_liquidite=chaine_hook, decision_grand_risque=chaine_hook,
                           decision_solvabilite=chaine_hook, decision_resistance=chaine_hook,
                           decision_transmission=chaine_hook, decision_change=chaine_hook,
                           decision_taux=chaine_hook, decision_operationnel=chaine_hook,
                           decision_concentration=chaine_hook, decision_intrajournalier=chaine_hook,
                           decision_levier=chaine_hook, decision_coussins=chaine_hook,
                           decision_parties_liees=chaine_hook, decision_immobilisations=chaine_hook,
                           decision_redressement=chaine_hook, decision_cyberincident=chaine_hook,
                           decision_cybersecurite=chaine_hook, decision_dirigeants=chaine_hook)
    decisions.hooks.update(promotion_modele=promotion_hook, cloture_dossier=case_hook, mission_etape=mission_hook,
                           publication_assistant=publication_hook, retablissement_document=restore_hook,
                           publication_modele_mission=mission_model_hook, activation_outil_mcp=mcp_hook,
                           installation_pack=pack_hook, validation_reglementaire=validation_hook,
                           profil_reglementaire=profil_hook, activation_connecteur=connector_hook)
    if settings.DEMO:
        from .demo_seed import seed
        await seed(store, codex)
        from .demo_seed import seed_chaines
        await _calendriers(STATE["chaines"])
        await _safe(seed_chaines(STATE["chaines"]), "jeu de démonstration des chaînes")
        from .demo_seed import seed_obligations
        await _safe(seed_obligations(store, settings.DEMO_ZONE if settings.DEMO_ZONE in ("umoa", "cemac") else "umoa"),
                    "calendrier réglementaire (démonstration)")
        await _safe(STATE["chaines"].ouvertures_automatiques(tools.REGISTRY, par="Démonstration"),
                    "ouvertures automatiques (démonstration)")
        from .demo_seed import seed_etats
        await _safe(seed_etats(STATE["chaines"]), "revues d'états (démonstration)")
        from .demo_seed import seed_courriels
        await _safe(seed_courriels(STATE["chaines"]), "courriels (démonstration)")
        from .demo_seed import seed_lbcft
        await _safe(seed_lbcft(store), "suivi LBC/FT (démonstration)")
        if settings.DEMO_ZONE != "cemac":
            from .demo_seed import seed_penalites
            await _safe(seed_penalites(store), "pénalités de retard (démonstration)")
    from . import mcp_client
    if mcp_client.config():  # chaque instance tient sa propre liste d'outils tiers (actualisée toutes les 10 min)
        STATE["mcp_client"] = asyncio.create_task(mcp_client.loop())
    if settings.SURVEILLANCE_ENABLED:  # instance de traitement unique, élue par verrou PostgreSQL
        if await store.prendre_role_traitement():
            _demarrer_traitement(store, codex, decisions)
        else:
            STATE["election"] = asyncio.create_task(_election(store, codex, decisions))
    yield
    for k in ("election", "vigie", "menage", "slo", "diffusion", "mcp_client", "federation", "reindex"):
        if t := STATE.pop(k, None):
            t.cancel()
    await STATE["surveillance"].stop()
    STATE["missions"].stop()
    await scoring.REGISTRY.stop()
    await decisions.stop()
    await audit.JOURNAL.stop()


async def _arreter_traitement(decisions):
    """Rôle perdu : toutes les tâches de l'instance de traitement s'arrêtent AVANT qu'un autre processus les reprenne."""
    STATE["traitement"] = False
    for k in ("menage", "slo", "diffusion", "federation", "reindex", "chaines_auto", "chaines_urgences"):
        if t := STATE.pop(k, None):
            t.cancel()
    await STATE["surveillance"].stop()
    STATE["missions"].stop()
    await decisions.stop()
    await audit.JOURNAL.stop()


async def _vigie_traitement(store, codex, decisions, every=15):
    """Instance élue : vérifie qu'elle tient toujours son verrou ; sinon s'arrête et se remet en attente."""
    while STATE.get("traitement"):
        await asyncio.sleep(every)
        if not await store.toujours_elu():
            logging.getLogger("sovra.traitement").critical(
                "instance de traitement : verrou PostgreSQL perdu (connexion coupée) — tâches arrêtées, remise en attente")
            await _arreter_traitement(decisions)
            STATE["election"] = asyncio.create_task(_election(store, codex, decisions))
            return


def _demarrer_traitement(store, codex, decisions):
    """Tâches de l'instance de traitement UNIQUE (un seul processus parmi les workers et réplicas)."""
    STATE["traitement"] = True
    STATE["vigie"] = asyncio.create_task(_vigie_traitement(store, codex, decisions))
    STATE["surveillance"].start()
    STATE["missions"].start()  # reprise des missions dont le bail a expiré
    decisions.start()  # escalade des demandes échues (instance de traitement unique)
    audit.JOURNAL.start(settings.AUDIT_SEAL_EVERY_S, settings.AUDIT_VERIFY_EVERY_S)  # scellement + vérification
    STATE["menage"] = asyncio.create_task(_housekeeping(store))
    STATE["reindex"] = asyncio.create_task(_safe(codex.check_embeddings(), "réindexation"))
    STATE["slo"] = asyncio.create_task(_slo_loop(store))
    from . import diffusion
    STATE["diffusion"] = asyncio.create_task(diffusion.loop(store))
    STATE["chaines_auto"] = asyncio.create_task(_chaines_auto_loop())
    STATE["chaines_urgences"] = asyncio.create_task(_chaines_urgences_loop())
    if groupe.actif() and any(groupe.distante(f) for f in groupe.filiales()) and not groupe.instance_locale():
        STATE["federation"] = asyncio.create_task(_federation_loop(store, codex))


async def _election(store, codex, decisions, every=30):
    """Processus en attente : reprend le rôle de traitement si l'instance qui le tenait s'arrête."""
    while True:
        await asyncio.sleep(every)
        try:
            if await store.prendre_role_traitement():
                logging.getLogger("sovra.traitement").info("instance de traitement : rôle repris par ce processus")
                _demarrer_traitement(store, codex, decisions)
                return
        except Exception:
            logging.getLogger("sovra.traitement").exception("élection de l'instance de traitement")


async def purge(store):
    """Durées de conservation : conversations et lacunes au-delà du délai configuré sont effacées."""
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    out = {}
    for kind, days in (("conversation", settings.CONVERSATIONS_RETENTION_DAYS), ("lacune", settings.GAPS_RETENTION_DAYS),
                       ("candidat_recherche", settings.GAPS_RETENTION_DAYS), ("notification", 90),
                       ("envoi", 30), ("mcp_quota", 2)):
        out[kind] = await store.purge_objects(kind, (now - timedelta(days=days)).isoformat())
    if any(out.values()):
        await audit.record("conservation.purge", "SOVRA", None, **out)
    return out


async def _cal():
    """Calendrier des jours ouvrés du siège (profil réglementaire validé)."""
    from .profil import calendrier
    return calendrier(await STATE["profil"].get()) if STATE.get("profil") else None


async def _cal_de(filiale=None):
    """Calendrier des jours ouvrés du PAYS de la filiale : fériés de son profil réglementaire, pays déclaré dans la
    configuration du groupe ; hors groupe, celui du siège."""
    from .profil import calendrier
    from .feries import Calendrier, PAYS
    if not groupe.actif() or not filiale or not STATE.get("profil"):
        return await _cal()
    try:
        prof = await STATE["profil"].get(filiale) or {}
    except Exception:
        prof = {}
    cal = calendrier(prof)
    pays = (groupe.filiales().get(filiale) or {}).get("pays")
    if isinstance(pays, list):
        pays = pays[0] if pays else None
    if pays and pays in PAYS and pays != cal.code:     # pays sans fériés connus : week-ends et ajouts du profil
        fe = prof.get("feries") or {}
        cal = Calendrier(pays, fe.get("ajouts"), fe.get("retraits"))
    return cal


async def _calendriers(ch):
    """Calendrier du siège et de chaque filiale locale, rafraîchis sur le moteur des chaînes (échéances en jours
    ouvrés du pays du dossier)."""
    ch.cal = await _cal()
    ch.cals_filiales = {f: await _cal_de(f) for f in groupe.locales()} if groupe.actif() else {}
    return ch


async def _safe(coro, what):
    try:
        return await coro
    except Exception:
        logging.getLogger("sovra").exception(what)


async def _federation_loop(store, codex):
    """Reprise des diffusions vers les instances nationales restées injoignables."""
    while True:
        await asyncio.sleep(settings.FEDERATION_REPRISE_S)
        await _safe(federation.CLIENT.reprendre_file(store, codex), "reprise des diffusions")


async def _chaines_auto_loop(premier=90):
    """Ouvertures automatiques des chaînes (revues KYC à échéance, impayés) : instance de traitement unique."""
    await asyncio.sleep(premier)
    while True:
        heures = 6.0
        try:
            ch = STATE.get("chaines")
            if ch:
                await _calendriers(ch)
                await ch.ouvertures_automatiques(tools.REGISTRY)
                heures = float(ch.params["ouverture_auto"]["intervalle_h"])
        except asyncio.CancelledError:
            raise
        except Exception:   # jamais d'arrêt silencieux de la boucle : erreur journalisée, passage suivant au cycle
            logging.getLogger("sovra").exception("ouvertures automatiques des chaînes")
        await asyncio.sleep(max(1.0, heures) * 3600)


async def _chaines_urgences_loop(premier=150):
    """Passage rapproché des ouvertures automatiques limité aux cyberincidents (délais de notification en heures)."""
    await asyncio.sleep(premier)
    while True:
        minutes = 30.0
        try:
            ch = STATE.get("chaines")
            if ch:
                minutes = float(ch.params["ouverture_auto"]["cyberincidents_intervalle_min"])
                await ch.ouvertures_urgentes(tools.REGISTRY)
        except asyncio.CancelledError:
            raise
        except Exception:   # jamais d'arrêt silencieux : erreur journalisée, passage suivant au cycle
            logging.getLogger("sovra").exception("ouvertures urgentes (cyberincidents)")
        await asyncio.sleep(max(5.0, minutes) * 60)


async def _slo_loop(store):
    from . import slo
    while True:
        await _safe(slo.check_and_notify(store), "objectifs de service")
        await asyncio.sleep(300)


async def _housekeeping(store):
    from . import vigie
    while True:
        try:
            await purge(store)
            await vigie.daily(store, STATE["codex"], STATE["llm"])
        except Exception:
            logging.getLogger("sovra").exception("tâches périodiques")
        try:
            from . import obligations
            # échéances réglementaires : J-15, J-5, J, retard — par filiale, sur le calendrier de son pays
            await obligations.remind(store, cal=await _cal(), cibles=await _obligation_cibles() if groupe.actif() else None)
        except Exception:
            logging.getLogger("sovra").exception("rappels des obligations")
        try:
            await STATE["rappro"].daily()  # rapprochement mobile money de la veille (et jours partiels)
            await STATE["mes"].periodic_controls()  # points de contrôle d'exactitude des connecteurs en service
        except Exception:
            logging.getLogger("sovra").exception("rapprochement quotidien")
        try:
            await mcp_resync(store, STATE["codex"])  # documents MCP importés : nouvelle version s'ils ont changé
        except Exception:
            logging.getLogger("sovra").exception("resynchronisation MCP")
        from . import annuaire
        if annuaire.actif():  # toutes les 6 h : arrivées, départs et changements de rôle
            try:
                await annuaire.sync(store)
            except Exception:
                logging.getLogger("sovra").exception("annuaire (l'annuaire existant est conservé)")
        await asyncio.sleep(6 * 3600)


# Documentation interactive de l'API : démonstration ou API_DOCS=1 seulement (cartographie de l'API non publiée)
_DOCS = settings.DEMO or os.environ.get("API_DOCS") == "1"
app = FastAPI(title=f"{settings.BRAND} Core", version=settings.VERSION, lifespan=lifespan,
              docs_url=None, openapi_url="/api/openapi.json" if _DOCS else None)
S = STATE  # raccourci

if _DOCS:
    from fastapi.openapi.docs import get_swagger_ui_html

    @app.get("/api/docs", include_in_schema=False)
    async def documentation_api():
        # swagger-ui-dist copié dans la console construite (web/scripts/copier-api-docs.mjs) : souveraineté, la page
        # ne charge rien hors de la plateforme
        return get_swagger_ui_html(openapi_url="/api/openapi.json", title=f"{settings.BRAND} Core — API",
                                   swagger_js_url="/api-docs/swagger-ui-bundle.js",
                                   swagger_css_url="/api-docs/swagger-ui.css", swagger_favicon_url="data:,")


def _origine(url):
    m = re.match(r"^(https?://[^/]+)", url or "")
    return m.group(1) if m else ""


def entetes_securite(docs=False):
    """Politique de sécurité du contenu : scripts, connexions et images de la seule plateforme. Une réponse du
    modèle détournée (injection dans un document) ne peut ni charger une image externe pour exfiltrer des données,
    ni exécuter de script ; la console ne peut pas être encadrée par un autre site."""
    sso = _origine(settings.OIDC_ISSUER)
    csp = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
           f"font-src 'self' data:; connect-src 'self'{' ' + sso if sso else ''}; frame-src 'none'; "
           f"frame-ancestors 'none'; object-src 'none'; base-uri 'self'; form-action 'self'{' ' + sso if sso else ''}")
    if docs:  # page Swagger UI seule (démonstration / API_DOCS=1) : fichiers servis par la plateforme, aucun CDN ;
        # seul le petit script d'initialisation de la page est en ligne
        csp = csp.replace("script-src 'self'", "script-src 'self' 'unsafe-inline'")
    return [(b"content-security-policy", csp.encode()), (b"x-content-type-options", b"nosniff"),
            (b"x-frame-options", b"DENY"), (b"referrer-policy", b"no-referrer"),
            (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), payment=()"),
            (b"cross-origin-opener-policy", b"same-origin"),
            (b"strict-transport-security", b"max-age=31536000; includeSubDomains")]


class EntetesSecurite:
    """Middleware ASGI pur (compatible avec les flux SSE) : en-têtes ajoutés à toute réponse HTTP."""

    def __init__(self, app_asgi):
        self.app = app_asgi
        self.entetes = entetes_securite()
        self.entetes_docs = entetes_securite(docs=True)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        entetes = self.entetes_docs if _DOCS and scope.get("path") == "/api/docs" else self.entetes

        async def envoyer(message):
            if message["type"] == "http.response.start":
                presents = {k.lower() for k, _ in message.get("headers", [])}
                message["headers"] = list(message.get("headers", [])) + [
                    (k, v) for k, v in entetes if k not in presents]
            await send(message)
        return await self.app(scope, receive, envoyer)


app.add_middleware(EntetesSecurite)


def sse(gen):
    async def wrap():
        try:
            async for ev in gen:
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
        except Exception as e:  # erreur remontée proprement à l'interface
            yield f"data: {json.dumps({'type': 'error', 'message': str(e)[:300]})}\n\n"
    return StreamingResponse(wrap(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ── Plateforme ───────────────────────────────────────────────────────────────
@app.get("/api/health")
async def health():
    return {"status": "ok", "version": settings.VERSION, "demo": settings.DEMO}


@app.get("/api/config")
async def config(authorization: str = Header(None)):
    """Avant connexion : seulement ce qu'il faut pour afficher la page de connexion (marque, mode d'authentification).
    Le plan matériel, les modèles, les adresses internes et l'organisation du groupe ne sont donnés qu'à un
    utilisateur authentifié (reconnaissance de la plateforme impossible sans compte)."""
    p = settings.platform()
    public = {"brand": p.get("brand"), "version": settings.VERSION, "demo": settings.DEMO, "domain": settings.DOMAIN,
              "auth": {"mode": settings.AUTH_MODE, "issuer": settings.OIDC_ISSUER, "client_id": settings.OIDC_CLIENT_ID}}
    if settings.AUTH_MODE != "demo" and not await auth.utilisateur_facultatif(authorization):
        return {**public, "public": True}
    return {**p, **public, "enabled_layers": settings.LAYERS}


class Login(BaseModel):
    password: str = Field(max_length=256)


# Compte local unique : frein GLOBAL (l'adresse IP peut être usurpée derrière un proxy). Compteur tenu dans la base,
# commun à tous les processus et à toutes les répliques (en 3.28, il était propre à chaque processus : 10 essais
# PAR processus, remis à zéro à chaque redémarrage).
FREIN = ("frein_connexion", "compte-local")


async def _echecs_recents(maintenant):
    o = await S["store"].get_object(*FREIN) or {}
    return [t for t in o.get("echecs") or [] if maintenant - t < 900]


@app.post("/api/login")
async def login(body: Login):
    if settings.AUTH_MODE != "local":
        raise HTTPException(400, "Connexion locale désactivée (SSO actif)")
    maintenant = time.time()
    echecs = await _echecs_recents(maintenant)
    if len(echecs) >= 10:  # 10 échecs en 15 min : connexion suspendue (audit + alerte de la conformité)
        raise HTTPException(429, "Trop d'échecs : connexion locale suspendue 15 minutes", headers={"Retry-After": "900"})
    if not settings.ADMIN_PASSWORD or not hmac.compare_digest(body.password.encode(), settings.ADMIN_PASSWORD.encode()):
        echecs = await _echecs_recents(maintenant) + [maintenant]
        await S["store"].put_object(*FREIN, {"echecs": echecs[-50:]})
        await audit.record("session.echec", "sovra.admin", None, echecs_15min=len(echecs))
        await asyncio.sleep(1.5)
        raise HTTPException(401, "Mot de passe incorrect")
    await S["store"].put_object(*FREIN, {"echecs": []})
    await audit.record("session.connexion", "sovra.admin", None)
    return {"token": auth.issue_local_token()}


@app.get("/api/me")
async def me(user=Depends(auth.current_user)):
    return {**user, "espaces": tools.espaces_for(user["roles"], user),
            "groupe": {**groupe.decrire(), "perimetre": groupe.perimetre(user), "filiale": groupe.filiale_de(user)}
            if groupe.actif() else {"actif": False}}


@app.get("/api/status")
async def status(user=Depends(auth.current_user)):
    p = settings.platform()
    svcs = await monitor.status(p.get("plan", {}).get("engine", "vllm"))
    up = sum(1 for s in svcs if s["status"] == "up")
    return {"services": svcs, "resume": {"total": len(svcs), "operationnels": up,
                                         "degrades": sum(1 for s in svcs if s["status"] == "degraded"),
                                         "hors_service": sum(1 for s in svcs if s["status"] == "down")},
            "uptime_s": int(time.time() - S["started"])}


@app.get("/api/metrics")
async def metrics(minutes: int = 30, user=Depends(auth.current_user)):
    return await monitor.metrics(max(5, min(minutes, 360)))


@app.get("/api/prism/objectifs")
async def slo_api(user=Depends(auth.current_user)):
    from . import slo
    return await slo.compute(S["store"])


@app.get("/metrics")
async def prometheus_metrics(request: Request):
    """Objectifs de service au format Prometheus. Réservé au réseau interne : refusé à travers le proxy TLS
    (en-tête X-Forwarded-For) et depuis une adresse non privée."""
    import ipaddress
    from . import slo
    host = request.client.host if request.client else ""
    try:
        private = ipaddress.ip_address(host).is_private or ipaddress.ip_address(host).is_loopback
    except ValueError:
        private = host in ("testclient", "localhost")
    if request.headers.get("x-forwarded-for") or not private:
        raise HTTPException(403, "Métriques réservées au réseau interne")
    return Response(slo.prometheus(await slo.compute(S["store"])), media_type="text/plain; version=0.0.4")


@app.get("/api/sobriete")
async def sobriete_api(user=Depends(auth.current_user)):
    """Plan de sobriété (budget mémoire, modèle retenu et pourquoi), file d'admission, cache, dernières mesures."""
    from . import sobriete
    p = settings.platform()
    mesures = {k: await S["store"].get_object("sobriete", f"mesure_{k}") for k in ("empreinte", "recette")}
    return {"plan": p.get("sobriete"), "materiel": (p.get("plan") or {}).get("hardware"),
            "moteur": {k: (p.get("plan") or {}).get(k) for k in ("engine", "chat_model", "modele_rapide", "contexte",
                                                                  "profil", "reranking", "docling", "accelerator")},
            "admission": await sobriete.ADMISSION.etat(),
            "cache": await sobriete.CACHE.etat(),
            "mesures": {k: v for k, v in mesures.items() if v},
            "qualite": {**quality.verdict_modeles(await S["store"].list_eval_runs(50),
                                                  (p.get("plan") or {}).get("chat_model") or settings.CHAT_MODEL,
                                                  (p.get("sobriete_config") or {}).get("qualite_min")),
                        "candidats": (p.get("sobriete_config") or {}).get("candidats") or []}}


@app.post("/api/sobriete/mesures")
async def sobriete_mesures(body: dict, user=Depends(auth.require("sovra-admin"))):
    """Rapport de « sovra sobriete mesurer | recette » : affiché par la console (le fichier local fait foi)."""
    kind = body.get("type")
    if kind not in ("empreinte", "recette") or not isinstance(body.get("rapport"), dict):
        raise HTTPException(400, "type (empreinte|recette) et rapport attendus")
    await S["store"].put_object("sobriete", f"mesure_{kind}", body["rapport"])
    await audit.record("sobriete.mesure", user.get("name"), kind)
    return {"ok": True}


@app.get("/api/alerts")
async def alerts(user=Depends(auth.current_user)):
    return {"alertes": await monitor.alerts()}


@app.get("/api/usage")
async def usage(days: int = 14, user=Depends(auth.current_user)):
    u = await S["store"].usage(max(1, min(days, 90)))
    pending = await S["store"].list_approvals("en_attente", filiale=groupe.filiale_de(user))
    esp = set(tools.espaces_for(user["roles"], user))
    docs = [d for d in await S["store"].list_documents() if not groupe.actif() or d["espace"] in esp]
    return {**u, "decisions_en_attente": len(pending), "documents": len(docs),
            "passages": sum(d.get("chunks", 0) for d in docs)}


# ── Packs réglementaires et calendrier des obligations ──────────────────────
PACK_ROLES = ("sovra-admin", "conformite", "responsable", "analyste-risque")


class PackInstall(BaseModel):
    motif: str = ""


@app.get("/api/packs")
async def packs_list(user=Depends(auth.require(*PACK_ROLES))):
    return {"packs": await S["packs"].list()}


@app.get("/api/packs/{pid}")
async def packs_view(pid: str, user=Depends(auth.require(*PACK_ROLES))):
    try:
        return await S["packs"].view(pid)
    except ValueError as e:
        raise HTTPException(404, str(e))


@app.get("/api/packs/{pid}/fiches/{domaine}")
async def packs_fiche(pid: str, domaine: str, user=Depends(auth.require(*PACK_ROLES))):
    try:
        return {"markdown": await S["packs"].fiche_md(pid, domaine)}
    except ValueError as e:
        raise HTTPException(404, str(e))


class PackValidation(BaseModel):
    cible: str
    ident: str
    statut: str = ""
    document_id: str = ""
    titre_local: str = ""
    commentaire: str = ""


@app.post("/api/packs/{pid}/validations")
async def packs_validation(pid: str, body: PackValidation, user=Depends(auth.require("sovra-admin", "conformite"))):
    try:
        return await S["packs"].request_validation(pid, body.model_dump(), user)
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.get("/api/packs-textes-officiels")
async def packs_official_docs(user=Depends(auth.require(*PACK_ROLES))):
    """Textes versés dans l'espace réglementaire (hors fiches de synthèse) : pièces possibles d'une confirmation."""
    docs = [d for d in await S["store"].list_documents() if d.get("espace") == "reglementaire"
            and d.get("status") == "pret" and not str(d.get("source") or d.get("filename") or "").startswith("pack-")]
    return {"documents": [{"id": d["id"], "titre": d.get("titre") or d.get("filename"), "version": d.get("version"),
                           "sha256": d.get("sha256")} for d in docs]}


@app.post("/api/packs/{pid}/installation")
async def packs_install(pid: str, body: PackInstall, user=Depends(auth.require("sovra-admin", "conformite"))):
    try:
        return await S["packs"].request_install(pid, body.motif, user)
    except ValueError as e:
        raise HTTPException(409, str(e))


class ObligationDone(BaseModel):
    periode: str
    commentaire: str
    motif_retard: str | None = Field(default=None, max_length=500)
    date_remise: str | None = Field(default=None, max_length=10)


class ObligationRule(BaseModel):
    periodicite: str
    regle: dict = Field(default_factory=dict)


async def _zone_de(filiale=None):
    """Zone réglementaire (umoa | cemac) d'une filiale : celle du groupe, sinon celle du profil ; UMOA par défaut."""
    try:
        prof = (await S["profil"].get(filiale if groupe.actif() else None)) if S.get("profil") else {}
    except Exception:
        prof = {}
    z = (groupe.zone(filiale) if groupe.actif() and filiale else None) or (prof or {}).get("zone")
    if z not in ("umoa", "cemac") and settings.DEMO:
        return settings.DEMO_ZONE      # banque fictive : zone choisie par SOVRA_DEMO_ZONE, sans avertissement
    if z not in ("umoa", "cemac"):
        logging.getLogger("sovra").warning("zone réglementaire inconnue pour la filiale %s (%r) : régime UMOA appliqué par défaut", filiale, z)
        return "umoa"
    return z


async def _normes_etats(filiale=None):
    """Normes prudentielles applicables à la filiale : paramètres des packs INSTALLÉS de sa zone (valeurs saisies dans le
    profil réglementaire prioritaires). Démonstration : pack de la zone du profil, ou UMOA, même non installé."""
    from . import packs as packs_mod
    prof = (await S["profil"].get(filiale if groupe.actif() else None)) if S.get("profil") else {}
    zone = (groupe.zone(filiale) if groupe.actif() and filiale else None) or prof.get("zone")
    out = {}
    for pid in packs_mod.available():
        p = packs_mod.load(pid)
        if not p.get("parametres_prudentiels") or (zone and pid != zone):
            continue
        inst = await S["store"].get_object(packs_mod.KIND, pid) or {}
        demo = settings.DEMO and inst.get("statut") != "installe" and pid == (zone or "umoa")
        if inst.get("statut") != "installe" and not demo:
            continue
        for k, v in (packs_mod.effective(p, profil=prof).get("parametres_prudentiels") or {}).items():
            out.setdefault(k, {"valeur": v.get("valeur"), "libelle": v.get("libelle"),
                               "source": (p.get("nom") or f"pack {pid}") + (" (démonstration)" if demo else "")
                               + (", norme à confirmer" if v.get("statut") == "a_confirmer" else "")
                               + (", valeur saisie par la banque" if v.get("saisi_par_banque") else "")})
    return out


def _filiale_active(user):
    return (groupe.filiale_de(user) or groupe.siege()) if groupe.actif() else None


@app.get("/api/obligations")
async def obligations_list(user=Depends(auth.require(*PACK_ROLES))):
    from . import obligations
    f = _filiale_active(user)
    return {"obligations": await obligations.list_all(S["store"], await _cal_de(f), f)}


@app.post("/api/obligations/{oid}/realisation")
async def obligations_done(oid: str, body: ObligationDone, user=Depends(auth.require(*PACK_ROLES))):
    from . import obligations
    code = oid.split(":", 1)[-1]
    if S.get("etats") and any(e.get("obligation") == code for e in S["etats"].etats):
        # obligation couverte par des états contrôlés : l'attestation passe par leur revue (empreinte déposée)
        manquants, _ = await (await _chaines()).etats_non_deposes(code, body.periode, pack=oid.split(":", 1)[0])
        if manquants:
            raise HTTPException(409, "attestation impossible : l'obligation couvre des états contrôlés par SOVRA dont la "
                                     f"revue n'est pas terminée pour {body.periode} ({', '.join(manquants)}) ; le dépôt "
                                     "s'atteste dans le dossier de revue (menu Opérations)")
    f = _filiale_active(user)
    await _sans_dossier_ouvert(oid, body.periode, f)
    try:
        await obligations.mark_done(S["store"], oid, body.periode, body.commentaire, user, await _cal_de(f), filiale=f,
                                    motif_retard=body.motif_retard, date_remise=body.date_remise)
    except obligations.DejaAttestee as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))
    return {"obligations": await obligations.list_all(S["store"], await _cal_de(f), f)}


@app.put("/api/obligations/{oid}/regle")
async def obligations_rule(oid: str, body: ObligationRule, user=Depends(auth.require("sovra-admin", "conformite"))):
    from . import obligations
    try:
        await obligations.set_rule(S["store"], oid, body.periodicite, body.regle, user)
    except ValueError as e:
        raise HTTPException(422, str(e))
    return {"obligations": await obligations.list_all(S["store"], await _cal())}


# ── Calendrier réglementaire (échéances par filiale, remises, dossiers de production) ─────────────────────────
CALENDRIER_ROLES = PACK_ROLES + ("direction",)


async def _obligation_cibles(voir=None):
    """[(filiale, zone, calendrier de son pays)] : chaque filiale du groupe (hors groupe : l'établissement seul)."""
    if not groupe.actif():
        return [(None, None, await _cal())]
    return [(f, groupe.zone(f), await _cal_de(f)) for f in groupe.perimetre({"service": True}) if voir is None or voir(f)]


def _jour(v, defaut):
    if not v:
        return defaut
    try:
        return date.fromisoformat(v)
    except ValueError:
        raise HTTPException(422, f"date illisible : {v} (AAAA-MM-JJ)")


@app.get("/api/calendrier")
async def calendrier_vue(debut: str | None = None, fin: str | None = None,
                         user=Depends(auth.require(*CALENDRIER_ROLES))):
    """Échéances réglementaires de la fenêtre (par défaut : -30 → +90 jours) et retards non soldés, pour
    chaque filiale visible ; ponctualité sur 12 mois ; obligations encore à paramétrer."""
    from . import obligations
    auj = obligations.today()
    d0, d1 = _jour(debut, auj - timedelta(days=30)), _jour(fin, auj + timedelta(days=90))
    if d1 < d0 or (d1 - d0).days > 400:
        raise HTTPException(422, "fenêtre de 0 à 400 jours")
    objets = [o for o in await S["store"].list_objects(obligations.KIND, 500) if o.get("actif", True)]
    cibles = await _obligation_cibles(_voir(user))
    evts = obligations.evenements(objets, cibles, d0, d1, groupe.actif(), auj)
    proches = obligations.evenements(objets, cibles, auj, auj + timedelta(days=30), groupe.actif(), auj)
    lies = {e.get("obligation") for e in (S["etats"].etats if S.get("etats") else []) if e.get("obligation")}
    ouverts = {}
    for d in await S["store"].list_objects_filtre("chaine_dossier", egal={"chaine": "production_obligation"}):
        x = d.get("donnees") or {}
        if d.get("did") and not d.get("illisible") and d.get("statut") != "abandonne":
            ouverts[(x.get("obligation_id"), x.get("periode"), _normaliser_filiale(d.get("filiale")) if groupe.actif()
                     else None)] = {"id": d["did"], "reference": d["reference"], "statut": d["statut"]}
    for e in evts:
        e["par_etats"] = e["code"] in lies
        e["dossier"] = ouverts.get((e["obligation"], e["periode"], e["filiale"]))
    indicateurs = []
    for f, zone, cal_f in cibles:
        ponct = [obligations.ponctualite(o, auj, cal_f, f if groupe.actif() else None) for o in objets
                 if obligations.applicable(o, zone, groupe.actif())]
        mes = [e for e in proches if e["filiale"] == f]        # indépendant de la fenêtre affichée
        indicateurs.append({"filiale": f, "zone": zone,
                            "en_retard": sum(e["statut"] == "en_retard" for e in mes),
                            "a_venir_30j": sum(e["statut"] == "a_faire" and e["echeance"] <= (auj + timedelta(days=30)).isoformat()
                                               for e in mes),
                            "echues_12m": sum(x["echues"] for x in ponct),
                            "a_l_heure_12m": sum(x["a_l_heure"] for x in ponct),
                            "tardives_12m": sum(x["tardives"] for x in ponct),
                            "manquantes_12m": sum(x["manquantes"] for x in ponct)})
    a_parametrer = [{"id": o.get("id"), "libelle": o.get("libelle"), "pack": o.get("pack"), "note": o.get("note")}
                    for o in objets if o.get("periodicite") not in obligations.MOIS_PAR_PERIODE or not o.get("regle")]
    await audit.record("calendrier.consultation", user.get("name"), None, evenements=len(evts))
    return {"le": datetime.now(timezone.utc).isoformat(timespec="seconds"), "aujourdhui": auj.isoformat(),
            "debut": d0.isoformat(), "fin": d1.isoformat(), "groupe": groupe.actif(), "evenements": evts,
            "indicateurs": indicateurs, "a_parametrer": a_parametrer}


@app.get("/api/calendrier.ics")
async def calendrier_ics(user=Depends(auth.require(*CALENDRIER_ROLES))):
    """Échéances des 30 derniers jours et des 365 prochains, au format iCalendar (import dans la messagerie)."""
    from . import obligations
    auj = obligations.today()
    objets = await S["store"].list_objects(obligations.KIND, 500)
    evts = obligations.evenements(objets, await _obligation_cibles(_voir(user)), auj - timedelta(days=30),
                                  auj + timedelta(days=365), groupe.actif(), auj)
    banque = (settings.platform().get("brand") or {}).get("name") or "SOVRA"
    await audit.record("calendrier.export", user.get("name"), None, evenements=len(evts))
    return Response(obligations.ics(evts, f"Calendrier réglementaire — {banque}"), media_type="text/calendar; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="calendrier-reglementaire.ics"'})


class _RealisationCalendrier(BaseModel):
    obligation: str = Field(min_length=3, max_length=120)
    periode: str = Field(min_length=4, max_length=7)
    filiale: str | None = Field(default=None, max_length=80)
    commentaire: str = Field(default="", max_length=500)
    motif_retard: str | None = Field(default=None, max_length=500)
    date_remise: str | None = Field(default=None, max_length=10)


def _filiale_calendrier(user, filiale):
    """Filiale normalisée ; on n'atteste ou ne prépare que dans sa filiale ACTIVE."""
    if not groupe.actif():
        return None
    f = _normaliser_filiale(filiale)
    if not groupe.dans_filiale_active(user, f):
        raise HTTPException(403, "hors de votre filiale active : choisissez cette filiale pour agir sur son échéance")
    return f


async def _sans_dossier_ouvert(oid, periode, f):
    """Une échéance dont le dossier de production est en cours se solde par ce dossier (transmission à quatre yeux),
    jamais par une attestation manuelle qui le contournerait."""
    for d in await S["store"].list_objects_filtre("chaine_dossier", ["en_cours", "attente_validation"],
                                                  {"chaine": "production_obligation"}):
        x = d.get("donnees") or {}
        if d.get("did") and x.get("obligation_id") == oid and x.get("periode") == periode \
                and (_normaliser_filiale(d.get("filiale")) if groupe.actif() else None) == f:
            raise HTTPException(409, f"dossier de production {d.get('reference')} en cours : la remise s'atteste dans ce "
                                     "dossier, après la transmission approuvée à quatre yeux")


@app.post("/api/calendrier/realisation")
async def calendrier_realisation(body: _RealisationCalendrier, user=Depends(auth.require("conformite", "responsable",
                                                                                        "analyste-risque"))):
    """Attestation de la remise d'une échéance par une personne (motif obligatoire si tardive)."""
    from . import obligations
    f = _filiale_calendrier(user, body.filiale)
    code = body.obligation.split(":", 1)[-1]
    if S.get("etats") and any(e.get("obligation") == code for e in S["etats"].etats):
        raise HTTPException(409, "obligation couverte par des états contrôlés par SOVRA : le dépôt s'atteste dans le "
                                 "dossier de revue de chaque état (menu Opérations), qui solde l'échéance")
    await _sans_dossier_ouvert(body.obligation, body.periode, f)
    try:
        await obligations.mark_done(S["store"], body.obligation, body.periode, body.commentaire, user, await _cal_de(f),
                                    filiale=f, motif_retard=body.motif_retard, date_remise=body.date_remise)
    except obligations.DejaAttestee as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))
    return {"ok": True}


class _PreparerCalendrier(BaseModel):
    obligation: str = Field(min_length=3, max_length=120)
    periode: str = Field(min_length=4, max_length=7)
    filiale: str | None = Field(default=None, max_length=80)


@app.post("/api/calendrier/preparer")
async def calendrier_preparer(body: _PreparerCalendrier, user=Depends(auth.require("conformite", "responsable",
                                                                                   "analyste-risque"))):
    """Ouverture anticipée du dossier de production d'une échéance (données du calendrier, préparées ici)."""
    from . import obligations
    from .chaines import donnees_production
    f = _filiale_calendrier(user, body.filiale)
    o = await S["store"].get_object(obligations.KIND, body.obligation)
    if not o or not o.get("actif", True):
        raise HTTPException(404, "obligation inconnue")
    if S.get("etats") and any(e.get("obligation") == o.get("code") for e in S["etats"].etats):
        raise HTTPException(409, "obligation couverte par des états : sa production passe par la revue de chaque état")
    p = next((x for x in obligations.periods(o, back=12, cal=await _cal_de(f), filiale=f, ahead=2)
              if x["periode"] == body.periode), None)
    if p is None or p["statut"] == "fait":
        raise HTTPException(409, "période inconnue ou déjà remise")
    try:
        d = await (await _chaines()).creer("production_obligation", donnees_production(o, p["periode"], p["echeance"]),
                                           user, confiance=True)
    except ChaineError as e:
        raise HTTPException(409, str(e))
    return {"id": d["did"], "reference": d["reference"]}


# ── Profil réglementaire de l'établissement (quatre yeux) ─────────────────────
class ProfilDemande(BaseModel):
    proposition: dict
    motif: str = ""


@app.get("/api/profil")
async def profil_view(user=Depends(auth.require(*PACK_ROLES))):
    return await S["profil"].view(groupe.filiale_de(user))


@app.get("/api/profil/conversion")
async def profil_conversion(devise: str, user=Depends(auth.require("sovra-admin", "conformite"))):
    try:
        return await S["profil"].proposer_conversion(devise.upper(), groupe.filiale_de(user))
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.get("/api/profil/feries")
async def profil_feries(pays: str, annee: int, user=Depends(auth.require(*PACK_ROLES))):
    from . import feries
    try:
        return {"feries": [{"date": d, **v} for d, v in feries.jours(pays.upper(), annee).items()]}
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.post("/api/profil/demande")
async def profil_request(body: ProfilDemande, user=Depends(auth.require("sovra-admin", "conformite"))):
    try:
        return await S["profil"].request(body.proposition, body.motif, user, groupe.filiale_de(user))
    except ValueError as e:
        raise HTTPException(422, str(e))


# ── Serveurs MCP tiers (client) ──────────────────────────────────────────────
@app.get("/api/mcp/serveurs")
async def mcp_servers(user=Depends(auth.require("sovra-admin"))):
    from . import mcp_client
    return {"serveurs": [{"id": s["id"], "nom": s.get("nom") or s["id"], "url": s["url"], "roles": s.get("roles") or [],
                          "declares": s.get("outils") or [], **{k: v for k, v in mcp_client.ETAT.get(s["id"], {}).items()
                                                               if k not in ("nom", "url")}}
                         for s in mcp_client.config()]}


class McpActivation(BaseModel):
    motif: str = ""


@app.post("/api/mcp/outils/{name}/activation")
async def mcp_activate(name: str, body: McpActivation, user=Depends(auth.require("sovra-admin"))):
    from . import mcp_client
    try:
        return await mcp_client.request_activation(name, body.motif, user)
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.post("/api/mcp/outils/{name}/desactivation")
async def mcp_deactivate(name: str, user=Depends(auth.require("sovra-admin"))):
    from . import mcp_client
    try:
        await mcp_client.deactivate(name, user)
    except ValueError as e:
        raise HTTPException(404, str(e))
    return await mcp_servers(user)


class McpResourceImport(BaseModel):
    serveur: str
    uri: str
    espace: str = "general"
    niveau: str = "filiale"
    collection: str = ""


async def _mcp_import(store, codex, imp, user_name, user_sub, roles):
    """Importe (ou met à jour) un document MCP dans CODEX. → statut : importe | inchange."""
    from . import mcp_client
    raw, mime, nom, titre = await mcp_client.read_document(imp["serveur"], imp["uri"], roles)
    sha = hashlib.sha256(raw).hexdigest()
    key = f"{imp['serveur']}|{imp['uri']}|{imp['espace']}"
    prev = await store.get_object("mcp_import", hashlib.sha256(key.encode()).hexdigest()[:24]) or {}
    if prev.get("sha256") == sha:
        return {"statut": "inchange", "titre": titre}
    jid = new_id("job_")
    await store.create_job({"id": jid, "filename": nom, "collection": imp["collection"], "espace": imp["espace"],
                            "status": "en_file", "progress": 0, "message": "En file d'attente", "created_by": user_sub})
    await codex.ingest(jid, nom, raw, mime, imp["collection"], imp["espace"], titre, user_sub)
    job = next((j for j in await store.list_jobs() if j["id"] == jid), {})
    doc = next((d for d in await store.list_documents() if d.get("sha256") == sha), None)
    job["status"] = doc["status"] if doc else job.get("status")  # pret | quarantaine (sinon : erreur)
    await store.put_object("mcp_import", hashlib.sha256(key.encode()).hexdigest()[:24], {
        **imp, "titre": titre, "sha256": sha, "importe_le": audit.now(), "par": user_name, "job": jid,
        "resultat": job.get("status")})
    await audit.record("mcp.import_ressource", user_name, f"{imp['serveur']} {imp['uri']}", sha256=sha,
                       espace=imp["espace"], job=jid, resultat=job.get("status"))
    return {"statut": "importe", "titre": titre, "job": jid, "resultat": job.get("status"), "message": job.get("message")}


@app.post("/api/mcp/ressources/import")
async def mcp_resource_import(body: McpResourceImport, user=Depends(auth.require("sovra-admin", "conformite"))):
    """Un document de référence lu sur un serveur MCP entre dans la base de connaissance : conversion, contrôle
    d'injection, quarantaine, versions — puis il est resynchronisé toutes les 6 h (nouvelle version s'il change)."""
    espace = groupe.espace_ecriture(user, body.espace, body.niveau)
    if espace not in tools.espaces_for(user["roles"], user):
        raise HTTPException(403, "Espace documentaire non autorisé")
    imp = {"serveur": body.serveur, "uri": body.uri, "espace": espace,
           "collection": body.collection or settings.DEFAULT_COLLECTION, "roles": user["roles"]}
    try:
        return await _mcp_import(S["store"], S["codex"], imp, user.get("name"), user["sub"], user["roles"])
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))


async def mcp_resync(store, codex):
    """Resynchronisation des documents MCP importés (droits de l'auteur de l'import)."""
    out = []
    for imp in await store.list_objects("mcp_import", 1000):
        try:
            r = await _mcp_import(store, codex, {k: imp[k] for k in ("serveur", "uri", "espace", "collection", "roles")},
                                  "SOVRA (resynchronisation)", "sovra", imp.get("roles") or [])
            out.append(r["statut"])
        except Exception as e:
            logging.getLogger("sovra").warning("resynchronisation MCP %s : %s", imp.get("uri"), e)
            out.append("erreur")
    return out


@app.get("/api/mcp/invites")
async def mcp_prompts(user=Depends(auth.require("sovra-admin"))):
    from . import mcp_client
    return {"invites": await mcp_client.list_prompts()}


class McpPromptImport(BaseModel):
    serveur: str
    nom: str
    id: str
    arguments: dict = Field(default_factory=dict)
    empreinte: str = ""  # celle de l'aperçu examiné : l'import refuse une invite changée entre-temps


class McpPromptPreview(BaseModel):
    serveur: str
    nom: str
    arguments: dict = Field(default_factory=dict)


@app.post("/api/mcp/invites/apercu")
async def mcp_prompt_preview(body: McpPromptPreview, user=Depends(auth.require("sovra-admin"))):
    from . import mcp_client
    try:
        return await mcp_client.preview_prompt(body.serveur, body.nom, body.arguments, S["llm"])
    except ValueError as e:
        raise HTTPException(422, str(e))
    except Exception as e:
        raise HTTPException(502, f"Serveur MCP indisponible : {str(e)[:200]}")


async def _fetch_prompt(serveur, nom, arguments, empreinte=""):
    from . import mcp_client
    try:
        p = await mcp_client.get_prompt(serveur, nom, arguments, S["llm"])
    except ValueError as e:
        raise HTTPException(422, str(e))
    except Exception as e:
        raise HTTPException(502, f"Serveur MCP indisponible : {str(e)[:200]}")
    if empreinte and p["empreinte"] != empreinte:
        raise HTTPException(409, "L'invite a changé sur le serveur depuis l'aperçu : examinez le nouvel aperçu")
    return p


async def _set_origin(aid, serveur, nom, arguments, p, user, type_):
    st = S["studio"]
    o = await st.get(aid)
    o["origine_mcp"] = {"serveur": serveur, "invite": nom, "arguments": arguments, "empreinte": p["empreinte"],
                        "le": audit.now(), "par": user.get("name")}
    await st._save(o, user.get("name"), type_, f"consignes de l'invite MCP {serveur}/{nom}", empreinte_invite=p["empreinte"])
    await audit.record("mcp.import_invite", user.get("name"), aid, serveur=serveur, invite=nom, empreinte=p["empreinte"])
    return st.view(await st.get(aid))


@app.post("/api/mcp/invites/import")
async def mcp_prompt_import(body: McpPromptImport, user=Depends(auth.require("sovra-admin"))):
    """Amorce un BROUILLON d'assistant du Studio : il ne sera en service qu'après tests et validation à quatre yeux.
    La provenance (serveur, invite, arguments, empreinte) est conservée et présentée au valideur."""
    if await S["store"].get_object("assistant", body.id):
        raise HTTPException(409, "Un assistant porte déjà cet identifiant")
    p = await _fetch_prompt(body.serveur, body.nom, body.arguments, body.empreinte)
    await _studio(S["studio"].save_draft(body.id, {
        "name": body.nom.replace("_", " ").capitalize(), "description": p["description"][:300] or f"Importé de {body.serveur}",
        "prompt": p["texte"], "tools": ["rechercher_documents"], "roles": ["sovra-user"], "suggestions": []}, user))
    return await _set_origin(body.id, body.serveur, body.nom, body.arguments, p, user, "import_mcp")


class McpPromptReimport(BaseModel):
    empreinte: str = ""


@app.post("/api/studio/assistants/{aid}/reimport-invite")
async def mcp_prompt_reimport(aid: str, body: McpPromptReimport, user=Depends(auth.require("sovra-admin"))):
    """Reprend la nouvelle version de l'invite dans le BROUILLON (les tests ne valent plus : à relancer)."""
    o = await _studio(S["studio"].get(aid))
    org = o.get("origine_mcp")
    if not org:
        raise HTTPException(409, "Cet assistant n'a pas été importé d'une invite MCP")
    p = await _fetch_prompt(org["serveur"], org["invite"], org.get("arguments") or {}, body.empreinte)
    await _studio(S["studio"].save_draft(aid, {**o["brouillon"], "prompt": p["texte"]}, user))
    return await _set_origin(aid, org["serveur"], org["invite"], org.get("arguments") or {}, p, user, "reimport_mcp")


async def prompt_drift():
    """Brouillons importés d'une invite : l'invite a-t-elle changé sur le serveur depuis l'import ?"""
    from . import mcp_client
    out = []
    for o in await S["store"].list_objects("assistant", 500):
        org = o.get("origine_mcp")
        if not org:
            continue
        try:
            p = await mcp_client.preview_prompt(org["serveur"], org["invite"], org.get("arguments") or {})
            out.append({"assistant": o["id"], **{k: org[k] for k in ("serveur", "invite", "empreinte")},
                        "modifiee": p["empreinte"] != org["empreinte"], "empreinte_serveur": p["empreinte"]})
        except Exception as e:
            out.append({"assistant": o["id"], "serveur": org["serveur"], "invite": org["invite"], "erreur": str(e)[:150]})
    return out


@app.get("/api/mcp/invites/suivi")
async def mcp_prompt_drift(user=Depends(auth.require("sovra-admin"))):
    return {"suivi": await prompt_drift()}


@app.post("/api/mcp/serveurs/actualisation")
async def mcp_refresh(user=Depends(auth.require("sovra-admin"))):
    from . import mcp_client
    await mcp_client.refresh()
    await audit.record("mcp.actualisation", user.get("name"), None,
                       exposes=sum(len(e["exposes"]) for e in mcp_client.ETAT.values()))
    return await mcp_servers(user)


# ── Studio : modèles de mission ──────────────────────────────────────────────
async def _mm(coro):
    from .modeles_mission import ModeleError
    try:
        return await coro
    except ModeleError as e:
        raise HTTPException(e.status, e.message)
    except (PermissionError, ValueError) as e:
        raise HTTPException(422, str(e))


class MMCreate(BaseModel):
    id: str
    base: str | None = None


class MMTry(BaseModel):
    entrees: dict = Field(default_factory=dict)


class MMPublish(BaseModel):
    motif: str = ""


@app.get("/api/studio/missions")
async def mm_list(user=Depends(auth.require("sovra-admin"))):
    from .missions import MODELES as INTEGRES
    return {"modeles": await S["modeles_mission"].list(), "roles": auth.ALL_ROLES,
            "outils": [{"id": k, "description": v["description"]} for k, v in tools.SCHEMAS.items()],
            "integres": [{"id": k, "nom": m["nom"], "description": m["description"]} for k, m in INTEGRES.items()]}


@app.post("/api/studio/missions")
async def mm_create(body: MMCreate, user=Depends(auth.require("sovra-admin"))):
    return await _mm(S["modeles_mission"].create(body.id.strip(), body.base, user))


@app.get("/api/studio/missions/{mid}")
async def mm_get(mid: str, user=Depends(auth.require("sovra-admin"))):
    mm = S["modeles_mission"]
    o = await _mm(mm.get(mid))
    return {**mm.view(o, full=True), "controles": (await mm.checks(o))["liste"]}


@app.put("/api/studio/missions/{mid}")
async def mm_save(mid: str, body: dict, user=Depends(auth.require("sovra-admin"))):
    return await _mm(S["modeles_mission"].save_draft(mid, body, user))


@app.post("/api/studio/missions/{mid}/essai")
async def mm_try(mid: str, body: MMTry, user=Depends(auth.require("sovra-admin"))):
    return await _mm(S["modeles_mission"].try_draft(mid, body.entrees, user))


@app.post("/api/studio/missions/{mid}/publication")
async def mm_publish(mid: str, body: MMPublish, user=Depends(auth.require("sovra-admin"))):
    return await _mm(S["modeles_mission"].request_publication(mid, body.motif, user))


@app.post("/api/studio/missions/{mid}/{action}")
async def mm_active(mid: str, action: str, user=Depends(auth.require("sovra-admin"))):
    if action not in ("desactivation", "reactivation"):
        raise HTTPException(404, "Action inconnue")
    return await _mm(S["modeles_mission"].set_active(mid, action == "reactivation", user))


# ── Assistants ───────────────────────────────────────────────────────────────
@app.get("/api/assistants")
async def list_assistants(user=Depends(auth.current_user)):
    return {"assistants": agents.available(user["roles"], await agents.custom_assistants(S["store"]))}


# ── Studio d'assistants (sans code) ──────────────────────────────────────────
@app.get("/api/studio")
async def studio(user=Depends(auth.require("sovra-admin"))):
    rows = [S["studio"].view(o) for o in await S["store"].list_objects("assistant", 200)]
    return {"assistants": rows, "roles": auth.ALL_ROLES,
            "outils": [{"id": k, "description": v["description"]} for k, v in tools.SCHEMAS.items()],
            "integres": [{"id": k, "name": a["name"], "prompt": a["prompt"], "tools": a["tools"], "roles": a["roles"],
                          "suggestions": a.get("suggestions", []), "description": a.get("description", "")}
                         for k, a in agents.ASSISTANTS.items()],
            "regles_communes": agents.COMMON_RULES,
            "seuils": {"cas_min": studio_mod.CAS_MIN, "score_min": studio_mod.SCORE_MIN}}


async def _studio(coro):
    try:
        return await coro
    except studio_mod.StudioError as e:
        raise HTTPException(e.status, e.message)
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.get("/api/studio/assistants/{aid}")
async def studio_get(aid: str, user=Depends(auth.require("sovra-admin"))):
    return S["studio"].view(await _studio(S["studio"].get(aid)))


@app.put("/api/studio/assistants/{aid}")
async def studio_save(aid: str, body: dict, user=Depends(auth.require("sovra-admin"))):
    """Enregistre le BROUILLON (jamais mis en service directement)."""
    return await _studio(S["studio"].save_draft(aid, body, user))


@app.put("/api/studio/assistants/{aid}/cas")
async def studio_cases(aid: str, body: dict, user=Depends(auth.require("sovra-admin"))):
    return await _studio(S["studio"].set_cases(aid, body.get("cas") or [], user))


class StudioTry(BaseModel):
    question: str


@app.post("/api/studio/assistants/{aid}/essai")
async def studio_try(aid: str, body: StudioTry, user=Depends(auth.require("sovra-admin"))):
    return await _studio(S["studio"].try_draft(aid, body.question, user))


@app.post("/api/studio/assistants/{aid}/tests")
async def studio_tests(aid: str, user=Depends(auth.require("sovra-admin"))):
    return await _studio(S["studio"].start_tests(aid, user))


class StudioPublish(BaseModel):
    motif: str = ""


@app.post("/api/studio/assistants/{aid}/publication")
async def studio_publish(aid: str, body: StudioPublish, user=Depends(auth.require("sovra-admin"))):
    return await _studio(S["studio"].request_publication(aid, body.motif, user))


@app.post("/api/studio/assistants/{aid}/desactivation")
async def studio_deactivate(aid: str, user=Depends(auth.require("sovra-admin"))):
    return await _studio(S["studio"].deactivate(aid, user))


@app.post("/api/studio/assistants/{aid}/reactivation")
async def studio_reactivate(aid: str, user=Depends(auth.require("sovra-admin"))):
    return await _studio(S["studio"].reactivate(aid, user))


class StudioRestore(BaseModel):
    version: int


@app.post("/api/studio/assistants/{aid}/restauration")
async def studio_restore(aid: str, body: StudioRestore, user=Depends(auth.require("sovra-admin"))):
    return await _studio(S["studio"].restore(aid, body.version, user))


@app.delete("/api/studio/assistants/{aid}")
async def studio_delete(aid: str, user=Depends(auth.require("sovra-admin"))):
    return await _studio(S["studio"].delete(aid, user))


# ── Missions autonomes ───────────────────────────────────────────────────────
class MissionReq(BaseModel):
    modele: str
    entrees: dict = Field(default_factory=dict)


def _can_see(user, obj):
    if obj and not groupe.dans_filiale_active(user, obj.get("filiale")):  # cloisonnement par filiale d'abord
        return False
    return obj and ({"sovra-admin", "conformite"} & set(user["roles"]) or obj.get("owner") == user.get("sub"))


@app.get("/api/missions/modeles")
async def mission_models(user=Depends(auth.current_user)):
    return {"modeles": await S["missions"].modeles_for(user["roles"])}


@app.post("/api/missions")
async def mission_launch(body: MissionReq, user=Depends(auth.current_user)):
    try:
        return await S["missions"].launch(body.modele, body.entrees, user)
    except PermissionError as e:
        raise HTTPException(403, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.get("/api/missions")
async def mission_list(user=Depends(auth.current_user)):
    rows = [m for m in await S["store"].list_objects("mission", 100) if _can_see(user, m)]
    return {"missions": [{k: m.get(k) for k in ("id", "nom", "modele", "statut", "entrees", "etape_courante",
                                                 "lancee_le", "terminee_le", "consomme", "budget", "erreur")}
                         | {"etapes": len(m["etapes"]), "lanceur": m["lanceur"].get("name")} for m in rows]}


@app.get("/api/missions/{mid}")
async def mission_get(mid: str, user=Depends(auth.current_user)):
    m = await S["store"].get_object("mission", mid)
    if not _can_see(user, m):
        raise HTTPException(404, "Mission introuvable")
    return m


@app.get("/api/missions/{mid}/rapport")
async def mission_report(mid: str, user=Depends(auth.current_user)):
    m = await S["store"].get_object("mission", mid)
    if not _can_see(user, m) or not m.get("rapport"):
        raise HTTPException(404, "Rapport indisponible")
    return Response(m["rapport"], media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="mission-{mid}.md"'})


@app.post("/api/missions/{mid}/reprendre")
async def mission_resume(mid: str, user=Depends(auth.current_user)):
    m = await S["store"].get_object("mission", mid)
    if not _can_see(user, m):
        raise HTTPException(404, "Mission introuvable")
    try:
        return await S["missions"].resume(mid, user)
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.post("/api/missions/{mid}/annuler")
async def mission_cancel(mid: str, user=Depends(auth.current_user)):
    m = await S["store"].get_object("mission", mid)
    if not _can_see(user, m):
        raise HTTPException(404, "Mission introuvable")
    return await S["missions"].cancel(mid, user)


# ── Traces d'exécution des agents (audit) ────────────────────────────────────
@app.get("/api/traces")
async def trace_list(limit: int = 50, origine: str | None = None, user=Depends(auth.current_user)):
    owner = None if {"sovra-admin", "conformite"} & set(user["roles"]) else user.get("sub")
    rows = await S["store"].list_objects("trace", max(1, min(limit, 500)), owner=owner)
    rows = [r for r in rows if (not origine or r.get("origine", "").startswith(origine))
            and groupe.dans_filiale_active(user, r.get("filiale"))]
    return {"traces": [{k: r.get(k) for k in ("id", "origine", "assistant", "assistant_name", "utilisateur",
                                               "question", "created_at")}
                       | {"outils": sum(1 for e in r.get("evenements", []) if e["type"] == "tool_call"),
                          "verification": next((e.get("statut") for e in r.get("evenements", [])
                                                if e["type"] == "verification"), None)} for r in rows]}


@app.get("/api/traces/{tid}")
async def trace_get(tid: str, user=Depends(auth.current_user)):
    t = await S["store"].get_object("trace", tid)
    if not _can_see(user, t):
        raise HTTPException(404, "Trace introuvable")
    return t


# ── Serveur MCP (agents externes) ────────────────────────────────────────────
@app.post("/mcp")
async def mcp_endpoint(request: Request, user=Depends(auth.current_user)):
    origin = request.headers.get("origin")
    host = (origin or "").split("://")[-1].split(":")[0].rstrip("/")
    if origin and host != settings.DOMAIN and not host.endswith("." + settings.DOMAIN):  # anti « DNS rebinding »
        raise HTTPException(403, "Origine non autorisée")
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(mcp._err(None, -32700, "JSON invalide"), status_code=400)
    msgs = body if isinstance(body, list) else [body]
    out = [r for r in [await mcp.handle(m, user, S) for m in msgs] if r is not None]
    if not out:
        return Response(status_code=202)
    return JSONResponse(out if isinstance(body, list) else out[0])


@app.get("/mcp")
async def mcp_stream():
    return Response("Flux SSE non proposé : utilisez POST.", status_code=405, headers={"Allow": "POST"})


class ChatReq(BaseModel):
    assistant: str = "generaliste"
    messages: list = Field(default_factory=list)
    collection: str | None = None
    mode: str = "agent"  # agent | rag


@app.post("/api/chat")
async def chat(req: ChatReq, user=Depends(auth.current_user)):
    if not req.messages or req.messages[-1].get("role") != "user":
        raise HTTPException(422, "Le dernier message doit provenir de l'utilisateur.")
    msgs = [{"role": m["role"], "content": str(m.get("content", ""))[:20000]} for m in req.messages[-20:]]
    return sse(S["runner"].run(req.assistant, msgs, user, req.collection, req.mode))


class Feedback(BaseModel):
    interaction_id: str
    rating: int
    comment: str | None = None


@app.post("/api/feedback")
async def feedback(fb: Feedback, user=Depends(auth.current_user)):
    t = await S["store"].get_object("trace", fb.interaction_id)
    if not t or t.get("owner") != user.get("sub"):  # on ne note que ses propres échanges
        raise HTTPException(404, "Échange introuvable")
    rating = 1 if fb.rating > 0 else -1
    await S["store"].add_feedback({"interaction_id": fb.interaction_id, "rating": rating,
                                   "comment": (fb.comment or "")[:2000] or None, "user_id": user["sub"]})
    prev = await S["store"].get_object("retour", fb.interaction_id)
    if rating < 0 and not prev:
        await notifications.notify("retour.negatif", f"Avis négatif : {t.get('assistant_name') or t.get('assistant')}",
                                   (fb.comment or "")[:200], roles=["conformite"], lien="qualite", niveau="action",
                                   cle=f"ret:{fb.interaction_id}")
    if rating < 0:  # avis négatif : file d'examen par la conformité
        verif = next((e for e in t.get("evenements", []) if e["type"] == "verification"), {})
        await S["store"].put_object("retour", fb.interaction_id, {
            **{k: (prev or {}).get(k) for k in ("statut", "note", "traite_par", "traite_le")},
            "statut": (prev or {}).get("statut") or "a_traiter", "commentaire": (fb.comment or "")[:2000],
            "assistant": t.get("assistant"), "assistant_name": t.get("assistant_name"), "origine": t.get("origine"),
            "question": t.get("question", "")[:2000], "reponse": t.get("reponse", "")[:6000],
            "verification": verif.get("statut"), "utilisateur": user.get("name")}, owner=user.get("sub"))
    elif prev and prev.get("statut") == "a_traiter":  # l'utilisateur a changé d'avis
        await S["store"].delete_object("retour", fb.interaction_id)
    if rating > 0:  # question réelle jugée utile + document cité : candidat pour le banc de recherche
        evs = t.get("evenements", [])
        srcs = next((e.get("sources") for e in evs if e["type"] == "sources"), []) or []
        compte = {}  # document le PLUS cité dans la réponse (et non le premier venu)
        for n in quality.CITE_RE.findall(t.get("reponse", "")):
            titre = next((s_["titre"] for s_ in srcs if s_.get("n") == int(n)), None)
            if titre:
                compte[titre] = compte.get(titre, 0) + 1
        doc = max(compte, key=compte.get) if compte else None
        if doc:
            await S["store"].put_object("candidat_recherche", fb.interaction_id, {
                "question": t.get("question", "")[:500], "document": doc, "assistant": t.get("assistant"),
                "filiale": groupe.filiale_de(user) if groupe.actif() else None},
                owner=user.get("sub"))
    else:
        await S["store"].delete_object("candidat_recherche", fb.interaction_id)
    return {"ok": True}


@app.get("/api/retours")
async def feedback_queue(statut: str | None = None, user=Depends(auth.require("sovra-admin", "conformite"))):
    rows = [r for r in await S["store"].list_objects("retour", 300) if (not statut or r.get("statut") == statut)
            and groupe.dans_filiale_active(user, r.get("filiale"))]
    return {"retours": rows, "a_traiter": sum(1 for r in rows if r.get("statut") == "a_traiter")}


class RetourReq(BaseModel):
    statut: str
    note: str = ""


@app.post("/api/retours/{rid}")
async def feedback_handle(rid: str, body: RetourReq, user=Depends(auth.require("sovra-admin", "conformite"))):
    r = await S["store"].get_object("retour", rid)
    if not r or not groupe.dans_filiale_active(user, r.get("filiale")):
        raise HTTPException(404, "Retour introuvable")
    if body.statut not in ("corrige", "sans_suite") or len(body.note.strip()) < 5:
        raise HTTPException(422, "Statut « corrige » ou « sans_suite », avec une note d'au moins 5 caractères")
    r.update(statut=body.statut, note=body.note.strip()[:2000], traite_par=user.get("name"), traite_le=audit.now())
    await S["store"].put_object("retour", rid, {k: v for k, v in r.items()
                                                if k not in ("id", "owner", "created_at", "updated_at")})
    await audit.record("retour.traitement", user.get("name"), rid, statut=body.statut)
    return await S["store"].get_object("retour", rid)


# ── Notifications ────────────────────────────────────────────────────────────
@app.get("/api/notifications")
async def notif_list(user=Depends(auth.current_user)):
    return await notifications.for_user(S["store"], user)


class NotifRead(BaseModel):
    ids: list[str] = Field(default_factory=list)


class NotifPrefs(BaseModel):
    courriel: bool = True
    niveaux: list[str] = Field(default_factory=lambda: ["critique", "action"])


@app.get("/api/notifications/preferences")
async def notif_prefs(user=Depends(auth.current_user)):
    from . import diffusion
    cfg = diffusion.config()
    return {**await diffusion.prefs(S["store"], user.get("sub")), "courriel_actif": bool((cfg.get("courriel") or {}).get("actif")),
            "email": user.get("email")}


@app.put("/api/notifications/preferences")
async def notif_prefs_set(body: NotifPrefs, user=Depends(auth.current_user)):
    from . import diffusion
    return await diffusion.set_prefs(S["store"], user.get("sub"), body.courriel, body.niveaux)


@app.get("/api/notifications/envois")
async def notif_deliveries(user=Depends(auth.require("sovra-admin"))):
    from . import annuaire, diffusion
    rows = await S["store"].list_objects("envoi", 200)
    ann = await S["store"].list_objects("annuaire", 100000)
    cfg = diffusion.config()
    return {"envois": [{k: r.get(k) for k in ("id", "canal", "destinataire", "type", "niveau", "statut", "tentatives",
                                               "detail", "created_at", "envoye_le")} for r in rows],
            "resume": {s: sum(r["statut"] == s for r in rows) for s in ("a_envoyer", "en_cours", "envoye", "incertain",
                                                                         "refuse", "echec")},
            "courriel_actif": bool((cfg.get("courriel") or {}).get("actif")), "webhooks": len(cfg.get("webhooks") or []),
            "annuaire": {"personnes": len(ann), "synchronisees": sum(p.get("source") == "keycloak" for p in ann),
                         "derniere_synchro": max((p.get("synchro_le") or "" for p in ann), default="") or None,
                         "synchro_active": annuaire.actif(), "erreur": annuaire.ETAT["erreur"]}}


@app.post("/api/notifications/envois/{eid}/renvoi")
async def notif_resend(eid: str, user=Depends(auth.require("sovra-admin"))):
    from . import diffusion
    try:
        await diffusion.resend(S["store"], eid, user)
    except ValueError as e:
        raise HTTPException(409, str(e))
    return {"renvoye": eid}


@app.post("/api/notifications/annuaire/synchro")
async def notif_directory_sync(user=Depends(auth.require("sovra-admin"))):
    from . import annuaire
    if not annuaire.actif():
        raise HTTPException(409, "Synchronisation de l'annuaire indisponible (Keycloak non configuré ou mode démonstration)")
    r = await annuaire.sync(S["store"])
    await audit.record("annuaire.synchro", user.get("name"), None, **r)
    return r


@app.post("/api/notifications/test")
async def notif_test(user=Depends(auth.require("sovra-admin"))):
    nid = await notifications.notify("test", "Essai de diffusion des notifications", "Message d'essai.",
                                     utilisateur=user.get("sub"), roles=["sovra-admin"], lien="supervision",
                                     niveau="critique", cle=f"test:{user.get('sub')}:{time.time()}")
    return {"notification": nid}


@app.post("/api/notifications/lu")
async def notif_read(body: NotifRead, user=Depends(auth.current_user)):
    await notifications.mark_read(S["store"], user, body.ids or None)
    return await notifications.for_user(S["store"], user)


# ── Conversations : côté serveur, par utilisateur (rien dans le navigateur), durée de conservation ─
CONV_ID = re.compile(r"^[A-Za-z0-9_-]{6,64}$")


class ConvReq(BaseModel):
    assistant: str
    titre: str = ""
    messages: list = Field(default_factory=list)


async def _my_conv(cid, user):
    c = await S["store"].get_object("conversation", cid) if CONV_ID.match(cid) else None
    if not c or c.get("owner") != user.get("sub") or not groupe.dans_filiale_active(user, c.get("filiale")):
        raise HTTPException(404, "Conversation introuvable")  # même un administrateur ne lit pas celles d'autrui
    return c


@app.get("/api/conversations")
async def conv_list(user=Depends(auth.current_user)):
    rows = [r for r in await S["store"].list_objects("conversation", 100, owner=user.get("sub"))
            if groupe.dans_filiale_active(user, r.get("filiale"))]
    return {"conversations": [{"id": r["id"], "assistant": r.get("assistant"), "titre": r.get("titre"),
                               "messages": len(r.get("messages", [])), "updated_at": r["updated_at"]} for r in rows],
            "conservation_jours": settings.CONVERSATIONS_RETENTION_DAYS}


@app.get("/api/conversations/{cid}")
async def conv_get(cid: str, user=Depends(auth.current_user)):
    return await _my_conv(cid, user)


@app.put("/api/conversations/{cid}")
async def conv_put(cid: str, body: ConvReq, user=Depends(auth.current_user)):
    if not CONV_ID.match(cid):
        raise HTTPException(422, "Identifiant de conversation invalide")
    existing = await S["store"].get_object("conversation", cid)
    if existing and existing.get("owner") != user.get("sub"):
        raise HTTPException(404, "Conversation introuvable")
    data = {"assistant": body.assistant[:64], "titre": body.titre[:120], "messages": body.messages[-200:]}
    if len(json.dumps(data, ensure_ascii=False)) > 2_000_000:
        raise HTTPException(413, "Conversation trop volumineuse : commencez-en une nouvelle")
    await S["store"].put_object("conversation", cid, data, owner=user.get("sub"))
    return {"ok": True}


@app.delete("/api/conversations/{cid}")
async def conv_delete(cid: str, user=Depends(auth.current_user)):
    await _my_conv(cid, user)
    await S["store"].delete_object("conversation", cid)
    return {"ok": True}


# ── CODEX : connaissance ─────────────────────────────────────────────────────
@app.get("/api/documents")
async def documents(collection: str | None = None, user=Depends(auth.current_user)):
    esp = set(tools.espaces_for(user["roles"], user))
    docs = [d for d in await S["store"].list_documents(collection) if d["espace"] in esp]
    colls = await S["store"].collections()
    if groupe.actif():  # rien sur les collections d'une autre filiale, pas même leurs volumes
        par = {}
        for d in docs:
            if d.get("status") == "pret":
                c = par.setdefault(d["collection"], {"name": d["collection"], "documents": 0, "chunks": 0, "espaces": set()})
                c["documents"] += 1
                c["chunks"] += d.get("chunks") or 0
                c["espaces"].add(d["espace"])
        colls = [{**c, "espaces": sorted(c["espaces"])} for c in par.values()]
    return {"documents": docs, "collections": colls, "espaces": sorted(esp)}


MAX_FICHIER, MAX_ENVOI = 100 * 1024 * 1024, 300 * 1024 * 1024


@app.post("/api/documents")
async def upload(bg: BackgroundTasks, files: list[UploadFile] = File(...),
                 collection: str = Form(settings.DEFAULT_COLLECTION), espace: str = Form("general"),
                 remplace: str = Form(""), niveau: str = Form("filiale"),
                 user=Depends(auth.require("sovra-admin", "conformite", "analyste-risque", "data-scientist", "conseiller"))):
    titre = ""
    if remplace:  # nouvelle version explicite d'un document existant : même titre, même espace
        prev = await S["codex"]._doc(remplace)
        if not prev or prev["status"] not in ("pret", "quarantaine") or len(files) != 1:
            raise HTTPException(422, "Nouvelle version : un seul fichier, pour un document en vigueur")
        titre, espace, collection = prev["titre"], prev["espace"], prev["collection"]
        if "/" in espace:
            groupe.espace_ecriture(user, espace)  # droit d'écriture au niveau du document (filiale, régulateur, groupe)
    else:
        espace = groupe.espace_ecriture(user, espace, niveau)  # groupe inactif : inchangé
    if espace not in tools.espaces_for(user["roles"], user):
        raise HTTPException(403, "Espace documentaire non autorisé")
    if not settings.layer_on("codex") and not settings.DEMO:
        raise HTTPException(409, "La couche CODEX est désactivée")
    if len(files) > 20:
        raise HTTPException(413, "20 fichiers au plus par envoi")
    # 1. tout le lot est lu et contrôlé AVANT d'enregistrer quoi que ce soit : un envoi refusé ne laisse ni tâche
    #    « en file » orpheline ni entrée « document.ajout » dans le journal
    lus, total = [], 0
    for f in files:
        raw = await f.read(MAX_FICHIER + 1)  # lecture bornée : un fichier énorme n'est jamais chargé en entier
        if len(raw) > MAX_FICHIER:
            raise HTTPException(413, f"{f.filename} : 100 Mo maximum")
        total += len(raw)
        if total > MAX_ENVOI:
            raise HTTPException(413, "300 Mo au plus par envoi : répartissez les fichiers en plusieurs envois")
        lus.append((f, raw))
    jobs = []
    for f, raw in lus:
        jid = new_id("job_")
        await S["store"].create_job({"id": jid, "filename": f.filename, "collection": collection, "espace": espace,
                                     "status": "en_file", "progress": 0, "message": "En file d'attente",
                                     "created_by": user["sub"]})
        bg.add_task(S["codex"].ingest, jid, f.filename, raw, f.content_type, collection, espace, titre, user["sub"])
        # empreinte du fichier versé : la base documentaire qui fonde les réponses est elle-même traçable
        await audit.record("document.ajout", user.get("name"), jid, fichier=f.filename, collection=collection,
                           espace=espace, octets=len(raw), sha256=hashlib.sha256(raw).hexdigest())
        jobs.append(jid)
    return {"jobs": jobs}


@app.get("/api/jobs")
async def jobs(user=Depends(auth.current_user)):
    esp = set(tools.espaces_for(user["roles"], user))  # le nom d'un fichier RH ne s'affiche pas hors habilitation
    return {"jobs": [j for j in await S["store"].list_jobs() if j.get("espace") in esp]}


async def _doc_in_scope(doc_id, user):
    """Document visible ET modifiable par l'utilisateur (suppression, libération, rétablissement, original).
    Groupe multi-filiales : un document du régulateur ou du groupe se lit partout, mais ne se modifie que par les
    fonctions dont le périmètre couvre toutes les filiales concernées."""
    d = await S["codex"]._doc(doc_id)
    if not d or d["espace"] not in tools.espaces_for(user["roles"], user):
        raise HTTPException(404, "Document introuvable")
    groupe.espace_ecriture(user, d["espace"]) if "/" in d["espace"] else None
    return d


@app.delete("/api/documents/{doc_id}")
async def delete_doc(doc_id: str, user=Depends(auth.require("sovra-admin", "conformite"))):
    d = await _doc_in_scope(doc_id, user)
    await S["codex"].delete(doc_id)
    await audit.record("document.suppression", user.get("name"), doc_id, titre=d["titre"], version=d.get("version"),
                       sha256=d.get("sha256"))
    return {"ok": True}


@app.post("/api/documents/{doc_id}/liberation")
async def release_doc(doc_id: str, user=Depends(auth.require("sovra-admin", "conformite"))):
    await _doc_in_scope(doc_id, user)
    try:
        d = await S["codex"].release(doc_id, user)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except PermissionError as e:
        raise HTTPException(403, str(e))
    await audit.record("document.liberation", user.get("name"), doc_id, sha256=d.get("sha256"))
    return d


class RestoreReq(BaseModel):
    motif: str = ""


@app.post("/api/documents/{doc_id}/retablissement")
async def restore_doc(doc_id: str, body: RestoreReq, user=Depends(auth.require("sovra-admin", "conformite"))):
    await _doc_in_scope(doc_id, user)
    try:
        return await S["codex"].request_restore(doc_id, body.motif, user)
    except LookupError as e:
        raise HTTPException(409, str(e))
    except PermissionError as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.post("/api/documents/{doc_id}/original")
async def supply_original(doc_id: str, file: UploadFile = File(...),
                          user=Depends(auth.require("sovra-admin", "conformite"))):
    await _doc_in_scope(doc_id, user)
    try:
        raw = await file.read(MAX_FICHIER + 1)
        if len(raw) > MAX_FICHIER:
            raise HTTPException(413, "100 Mo maximum")
        return await S["codex"].supply_original(doc_id, raw, user)
    except LookupError as e:
        raise HTTPException(409, str(e))
    except PermissionError as e:
        raise HTTPException(422, str(e))


@app.get("/api/codex/originaux")
async def codex_originals(user=Depends(auth.require("sovra-admin", "conformite"))):
    return await S["codex"].originals.stats()


@app.post("/api/codex/originaux/migration")
async def codex_originals_migrate(user=Depends(auth.require("sovra-admin"))):
    """Déplace vers le stockage objet les originaux versés avant le passage à S3 (copie relue et vérifiée)."""
    o = S["codex"].originals
    if not o.s3:
        raise HTTPException(409, "Le stockage objet n'est pas configuré (core.originaux.stockage: s3)")
    r = await o.migrate()
    await audit.record("codex.originaux.migration", user.get("name"), None, deplaces=r["deplaces"],
                       echecs=len(r["echecs"]), octets=r["octets"])
    return {**r, "restants": len(await S["store"].list_originals("base"))}


@app.get("/api/codex/index")
async def codex_index(user=Depends(auth.require("sovra-admin", "conformite"))):
    return {"modele_actuel": settings.EMBED_MODEL, "collections": [
        {"collection": c["name"], **{k: v for k, v in (await S["codex"].meta(c["name"])).items()
                                     if k not in ("id", "owner", "created_at", "updated_at")}}
        for c in await S["store"].collections()]}


@app.post("/api/codex/reindexation")
async def codex_reindex(bg: BackgroundTasks, collection: str = settings.DEFAULT_COLLECTION,
                        user=Depends(auth.require("sovra-admin"))):
    bg.add_task(_safe, S["codex"].reindex(collection, user.get("name")), "réindexation")
    return {"lancee": True, "collection": collection}


@app.post("/api/documents/reanalyse")
async def docs_rescan(user=Depends(auth.require("sovra-admin", "conformite"))):
    return await S["codex"].rescan(user.get("name"))


@app.post("/api/codex/injection/mesure")
async def injection_measure(user=Depends(auth.require("sovra-admin", "conformite"))):
    """Ce que vaut la détection : règles (réglage et contrôle) et, hors démonstration, avis du modèle (contrôle)."""
    from . import injection
    reg, ctl, ctl2 = (injection.corpus("injections"), injection.corpus("injections_controle"),
                      injection.corpus("injections_controle2"))
    reels = {"pieges": [], "innocents": injection.corpus("innocents_reels")["innocents"]}
    ctl_all = {"pieges": ctl["pieges"] + ctl2["pieges"], "innocents": ctl["innocents"] + ctl2["innocents"]}
    r = {"regles": {"reglage": injection.measure(reg), "controle": injection.measure(ctl_all),
                    "textes_reels": injection.measure(reels)},
         "modele": None if settings.DEMO else await injection.measure_judge(S["llm"], ctl_all),
         "mode": settings.INJECTION_JUDGE, "le": audit.now(), "par": user.get("name")}
    await S["store"].put_object("injection_mesure", "dernier", r)
    await audit.record("codex.injection_mesure", user.get("name"), None, rappel_regles=r["regles"]["controle"]["rappel"],
                       rappel_modele=(r["modele"] or {}).get("rappel"))
    return r


@app.get("/api/codex/injection/mesure")
async def injection_measure_last(user=Depends(auth.require("sovra-admin", "conformite"))):
    return await S["store"].get_object("injection_mesure", "dernier") or {}


async def _titres_visibles(user):
    """Titres des documents en vigueur que l'utilisateur peut lire (espaces de ses rôles, filiale) : le banc de
    recherche mesure tout l'index, mais n'en montre à chacun que son périmètre."""
    esp = set(tools.espaces_for(user["roles"], user))
    return {d["titre"] for d in await S["store"].list_documents() if d["status"] == "pret" and d.get("espace") in esp}


def _masquer_mesure(r, visibles):
    if not r:
        return r
    hors = "(document hors de votre périmètre)"
    vis = {t.lower() for t in visibles}
    res = [{**x, "trouves": [t if (t or "").lower() in vis else hors for t in x.get("trouves") or []]}
           for x in r.get("resultats") or [] if any(x.get("attendu", "").lower() in t for t in vis)]
    cou = dict(r.get("couverture") or {})
    if "non_couverts" in cou:
        cou["non_couverts"] = [t for t in cou["non_couverts"] if t.lower() in vis]
    return {**r, "resultats": res, "couverture": cou}


@app.post("/api/codex/evaluation")
async def codex_eval(user=Depends(auth.require("sovra-admin", "conformite"))):
    return _masquer_mesure(await rag.record_measure(S["store"], S["codex"], user.get("name")),
                           await _titres_visibles(user))


@app.get("/api/codex/evaluation")
async def codex_eval_last(user=Depends(auth.require("sovra-admin", "conformite"))):
    r = await S["store"].get_object("codex_eval", "dernier") or {}
    hist = (await S["store"].get_object("codex_eval_hist", "banque") or {}).get("mesures", [])
    r = _masquer_mesure(r, await _titres_visibles(user))
    return {**r, "historique": [{k: h[k] for k in ("le", "cas", "hit1", "hitk", "mrr")} for h in hist]} if r else {}


@app.get("/api/codex/jeu")
async def codex_suite(user=Depends(auth.require("sovra-admin", "conformite"))):
    cases, source, demo = await rag.retrieval_suite(S["store"])
    vis = await _titres_visibles(user)
    vis_l = {t.lower() for t in vis}
    return {"cas": [c for c in cases if any(c["attendu"].lower() in t for t in vis_l)], "source": source,
            "jeu_demo": demo, "minimum_conseille": rag.ECHANTILLON_MIN,
            "candidats": await rag.suite_candidates(S["store"], S["codex"], cases, visibles=vis,
                                                    filiale=groupe.filiale_de(user) if groupe.actif() else None)}


class SuiteReq(BaseModel):
    cas: list


@app.put("/api/codex/jeu")
async def codex_suite_save(body: SuiteReq, user=Depends(auth.require("sovra-admin", "conformite"))):
    titres = [t.lower() for t in await _titres_visibles(user)]   # jamais un document hors du périmètre (oracle)
    cas, errs = [], []
    for i, c in enumerate(body.cas[:1000]):
        q, att = str(c.get("question", "")).strip(), str(c.get("attendu", "")).strip()
        if len(q) < 10 or len(att) < 3:
            errs.append(f"cas {i + 1} : question (10 car.) et document attendu requis")
        elif not any(att.lower() in t for t in titres):
            errs.append(f"cas {i + 1} : aucun document en vigueur ne correspond à « {att} »")
        else:
            cas.append({"id": str(c.get("id") or f"cas-{i + 1}")[:60], "question": q[:500], "attendu": att[:200]})
    if errs:
        raise HTTPException(422, " ; ".join(errs[:5]))
    # le jeu de la banque est commun : seuls les cas du périmètre de la personne sont remplacés ; ceux qu'elle ne voit
    # pas (autres espaces, autres filiales) sont conservés tels quels
    existants = (await S["store"].get_object("recherche_jeu", "banque") or {}).get("cas") or []
    hors = [c for c in existants if not any(c.get("attendu", "").lower() in t for t in titres)]
    cas = hors + cas
    await S["store"].put_object("recherche_jeu", "banque", {"cas": cas, "par": user.get("name")})
    await audit.record("codex.jeu", user.get("name"), None, cas=len(cas), empreinte=audit.fp(cas))
    return {"cas": len(cas)}


@app.get("/api/codex/lacunes")
async def codex_gaps(user=Depends(auth.require("sovra-admin", "conformite"))):
    rows = [r for r in await S["store"].list_objects("lacune", 500) if groupe.dans_filiale_active(user, r.get("filiale"))]
    return {"lacunes": rag.gaps_summary(rows)[:100], "total": len(rows)}


class SearchReq(BaseModel):
    query: str
    collection: str | None = None
    top_k: int = 8


@app.post("/api/search")
async def search(req: SearchReq, user=Depends(auth.current_user)):
    t0 = time.perf_counter()
    res = await S["codex"].retrieve(req.query, req.collection, tools.espaces_for(user["roles"], user), min(req.top_k, 20))
    from .coffre import DEGRADES
    deg = DEGRADES.get() or []
    return {"resultats": res, "duree_ms": int((time.perf_counter() - t0) * 1000),
            "avertissements": [f"Documents de la filiale {d['filiale']} non consultés : {d['motif']}" for d in deg]}


# ── MANDATE : décisions (quatre yeux) ────────────────────────────────────────
@app.get("/api/approvals")
async def approvals(status: str | None = None, pour_moi: bool = False, user=Depends(auth.current_user)):
    D = S["decisions"]
    # en attente : toutes ; historique : les 500 plus récentes
    rows = [D.decorate(a, user) for a in [await D.ensure(a) for a in await S["store"].list_approvals(
        status, filiale=groupe.filiale_de(user), limit=None if status == "en_attente" else 500)]
        if D.peut_consulter(a, user)]
    if pour_moi:
        rows = [a for a in rows if a.get("peut_signer")]
    return {"approvals": rows}


class Decision(BaseModel):
    decision: str  # approuvee | rejetee
    comment: str = ""


@app.post("/api/approvals/{aid}/decision")
async def decide(aid: str, d: Decision, user=Depends(auth.current_user)):
    """Signature d'une demande selon la matrice de délégation (rôles, paliers de montant, escalade)."""
    await _approval_dans_filiale(aid, user)
    try:
        return await S["decisions"].sign(aid, user, d.decision, d.comment)
    except DecisionError as e:
        raise HTTPException(e.status, e.message)
    except RegistryError as e:
        raise HTTPException(502, f"Registre MLflow : {e} — la demande reste en attente")


async def _approval_dans_filiale(aid, user):
    a = await S["store"].get_approval(aid)
    if not a or not groupe.dans_filiale_active(user, a.get("filiale")):  # une autre filiale : la demande n'existe pas
        raise HTTPException(404, "Demande introuvable")
    return a


@app.get("/api/approvals/{aid}")
async def approval_get(aid: str, user=Depends(auth.current_user)):
    a = await _approval_dans_filiale(aid, user)
    a = await S["decisions"].ensure(a)
    if not S["decisions"].peut_consulter(a, user):
        raise HTTPException(404, "Demande introuvable")
    return {**S["decisions"].decorate(a, user), "evenements": await S["store"].list_approval_events(aid)}


@app.get("/api/decisions/indicateurs")
async def decisions_kpis(user=Depends(auth.current_user)):
    return await S["decisions"].indicators(user)


@app.get("/api/decisions/matrice")
async def decisions_matrix(user=Depends(auth.current_user)):
    m = S["decisions"].matrice(groupe.filiale_de(user))
    from .decisions import LIBELLES_ROLES, LIBELLES_TYPES
    return {**{k: m[k] for k in ("devise", "delais_h", "escalade", "regles", "motif_min")},
            "libelles": {"types": LIBELLES_TYPES, "roles": LIBELLES_ROLES}}


# ── AUGUR : scoring ──────────────────────────────────────────────────────────
@app.post("/api/score/fraude")
async def score(tx: dict, user=Depends(auth.current_user)):
    try:
        return await scoring.score(tx)
    except InvalidInput as e:
        raise HTTPException(422, str(e))


@app.post("/api/score/credit")
async def score_credit(dossier: dict, user=Depends(auth.current_user)):
    try:
        return await scoring.score_credit(dossier)
    except InvalidInput as e:
        raise HTTPException(422, str(e))


# ── AUGUR : registre des modèles, dérive, promotion à quatre yeux ────────────
def _kind(kind):
    if kind not in MODELES_AUGUR:
        raise HTTPException(404, "Modèle inconnu (fraude | credit)")
    return kind


@app.get("/api/augur/modeles")
async def augur_models(user=Depends(auth.current_user)):
    R, out = scoring.REGISTRY, []
    for k in MODELES_AUGUR:
        spec = R.models[k].spec
        try:
            versions, err = await R.versions(k), None
        except RegistryError as e:
            versions, err = [], str(e)
        out.append({"type": k, "nom": MODELES_AUGUR[k], "en_service": {
            **R.models[k].ident, "version_modele": spec.get("version"), "metriques": spec["metriques"],
            "equite": spec.get("equite"), "seuils": spec["seuils"], "performance_seuils": spec.get("performance_seuils"),
            "calibration": spec.get("calibration"), "entrainement": spec.get("entrainement"),
            "coefficients": spec["coefficients"]}, "registre": {**R.meta[k], "erreur_liste": err},
            "derive": R.drift(k), "versions": versions})
    return {"modeles": out, "registre_configure": bool(R.url)}


@app.get("/api/augur/modeles/{kind}/fiche")
async def augur_card(kind: str, version: str | None = None, user=Depends(auth.current_user)):
    try:
        text = await scoring.REGISTRY.fiche(_kind(kind), version)
    except RegistryError as e:
        raise HTTPException(502, str(e))
    return {"type": kind, "version": version, "fiche": text}


@app.get("/api/augur/modeles/{kind}/controles/{version}")
async def augur_checks(kind: str, version: str, user=Depends(auth.current_user)):
    try:
        return await scoring.REGISTRY.controles(_kind(kind), version)
    except (RegistryError, ValueError) as e:
        raise HTTPException(502, str(e))


class Promotion(BaseModel):
    version: str
    motif: str = ""


@app.post("/api/augur/modeles/{kind}/promotion")
async def augur_promote(kind: str, body: Promotion, user=Depends(auth.require("data-scientist", "analyste-risque"))):
    try:
        c = await scoring.REGISTRY.controles(_kind(kind), body.version)
    except (RegistryError, ValueError) as e:
        raise HTTPException(502, str(e))
    if not c["conforme"]:
        raise HTTPException(422, {"message": "Contrôles bloquants non satisfaits", "controles": c["controles"]})
    if any(a["kind"] == "promotion_modele" and a["payload"].get("type") == kind and a["payload"].get("version") == body.version
           for a in await S["store"].list_approvals("en_attente")):
        raise HTTPException(409, "Une demande de mise en production est déjà en attente pour cette version")
    m, p = c["metriques"], c["metriques_production"]
    return await S["store"].create_approval({
        "id": new_id("act_"), "kind": "promotion_modele", "risk": "eleve" if kind == "credit" else "modere",
        "title": f"Mise en production du modèle {MODELES_AUGUR[kind]} v{body.version}",
        "summary": f"AUC {m['auc']} (en production : {p['auc']}) · Gini {m['gini']} · KS {m['ks']}"
                   + (f" · ratio d'impact {c['equite']['ratio_impact']}" if c.get("equite") else "")
                   + (f". Motif : {body.motif}" if body.motif else ""),
        "payload": {"type": kind, "version": body.version, "controles": c["controles"]},
        "requested_by": user.get("name"), "assistant": "augur"})


@app.post("/api/tools/pret")
async def pret(body: dict, user=Depends(auth.current_user)):
    try:
        return tools.simuler_pret(**body)
    except (TypeError, tools.InvalidInput) as e:
        raise HTTPException(422, str(e))


# ── Surveillance temps réel ──────────────────────────────────────────────────
@app.get("/api/surveillance")
async def surveillance(statut: str | None = None, user=Depends(auth.require("conformite", "analyste-risque"))):
    sv = S["surveillance"]
    alerts = await S["store"].list_alerts(statut, filiale=groupe.filiale_de(user))
    return {"actif": sv.active, "sources": sv.status, "seuils": sv.seuils, "alertes": alerts,
            "compteurs": {n: sum(1 for a in alerts if a["niveau"] == n) for n in ("critique", "élevé", "modéré")}}


@app.get("/api/surveillance/flux")
async def surveillance_flux(user=Depends(auth.require("conformite", "analyste-risque"))):
    """Flux des nouvelles alertes. Lecture périodique de la base : fonctionne aussi lorsque la surveillance
    tourne dans un autre conteneur (déploiement Kubernetes à plusieurs réplicas)."""
    async def gen():
        fil = groupe.filiale_de(user)
        seen = {a["id"] for a in await S["store"].list_alerts(limit=100, filiale=fil)}
        yield {"type": "battement"}
        while True:
            await asyncio.sleep(2)
            for a in reversed(await S["store"].list_alerts(limit=50, filiale=fil)):
                if a["id"] not in seen:
                    seen.add(a["id"])
                    yield {"type": "alerte", "alerte": a}
            yield {"type": "battement"}
    return sse(gen())


class AlertUpdate(BaseModel):
    statut: str  # en_analyse | close
    commentaire: str = ""


@app.post("/api/surveillance/alertes/{aid}")
async def alert_update(aid: str, u: AlertUpdate, user=Depends(auth.require("conformite", "analyste-risque"))):
    if u.statut not in ("en_analyse", "close"):
        raise HTTPException(422, "Statut invalide")
    if u.statut == "close" and len(u.commentaire.strip()) < 5:
        raise HTTPException(422, "Motif de clôture obligatoire")
    a = await S["store"].get_alert(aid)
    if not a or not groupe.dans_filiale_active(user, a.get("filiale")):
        raise HTTPException(404, "Alerte introuvable")
    # journal d'audit chaîné : qui a clos ou repris quelle alerte LCB-FT, depuis quel état (l'alerte elle-même est
    # réécrite : sans cette trace, une clôture ne laisserait rien d'infalsifiable)
    await audit.record("surveillance.alerte.statut", user.get("name"), aid, avant=a.get("statut"), apres=u.statut,
                       niveau=a.get("niveau"), traite_avant=a.get("traite_par"), motif=audit.fp(u.commentaire.strip()))
    return await S["store"].update_alert(aid, statut=u.statut, commentaire=u.commentaire, traite_par=user.get("name"))


# ── Chaînes de traitement (crédit, réclamations, revue KYC, recouvrement) ────
from .chaines import DEFINITIONS as CHAINES_DEF, ChaineError  # noqa: E402

CHAINES_LECTEURS = {cid: sorted(set(c["createurs"]) | {r for e in c["etapes"] for r in e.get("roles") or []} | {"direction"})
                    for cid, c in CHAINES_DEF.items()}
CHAINES_ROLES = sorted({r for v in CHAINES_LECTEURS.values() for r in v})


def _peut_lire_chaine(user, cid):
    roles = set(user.get("roles") or [])
    return "sovra-admin" in roles or bool(roles & set(CHAINES_LECTEURS.get(cid, [])))


async def _chaines():
    return await _calendriers(S["chaines"])


async def _chaine_dossier(did, user):
    """Dossier visible : même filiale active et chaîne lisible par l'un de ses rôles ; sinon introuvable."""
    ch = await _chaines()
    d = await ch.get(did)
    if not d or not groupe.dans_filiale_active(user, d.get("filiale")) or not _peut_lire_chaine(user, d["chaine"]) \
            or (d["chaine"] == "courrier" and not _courriel_visible(user, d)):
        raise HTTPException(404, "Dossier introuvable")
    return await ch.reconcilier(d)   # décision déjà rendue mais pas encore appliquée (dossier occupé) : appliquée ici


async def _chaine_action(coro):
    from .chaines import ChaineConflit, ChaineIntrouvable
    try:
        return await coro
    except ChaineIntrouvable as e:
        raise HTTPException(404, str(e))
    except ChaineConflit as e:
        raise HTTPException(409, str(e))
    except ChaineError as e:
        raise HTTPException(409 if "actualisez" in str(e) else 422, str(e))
    except PermissionError as e:
        raise HTTPException(403, str(e))


@app.get("/api/chaines")
async def chaines_catalogue(user=Depends(auth.require(*CHAINES_ROLES))):
    ch = await _chaines()
    k = await ch.indicateurs(groupe.filiale_de(user))
    return {"chaines": [dict(c, indicateurs=k[c["id"]]) for c in ch.catalogue(user) if _peut_lire_chaine(user, c["id"])]}


@app.get("/api/chaines/dossiers")
async def chaines_liste(chaine: str | None = None, statut: str | None = None, moi: bool = False,
                        user=Depends(auth.require(*CHAINES_ROLES))):
    ch = await _chaines()
    dossiers = [d for d in await ch.lister(user, chaine, statut, groupe.filiale_de(user)) if _peut_lire_chaine(user, d["chaine"])
                and (d["chaine"] != "courrier" or _courriel_visible(user, d))]
    dossiers = [await ch.reconcilier(d) if d.get("statut") == "attente_validation" else d for d in dossiers]
    rows = [ch.resume(d, user) for d in dossiers if d]
    if moi:
        rows = [r for r in rows if r["a_traiter_par_moi"]]
    rang = {"critique": 0, "elevee": 1, "normale": 2}
    rows.sort(key=lambda r: (r["statut"] not in ("en_cours", "attente_validation"), not r["en_retard_etape"],
                             not r["a_traiter_par_moi"], rang.get(r.get("priorite"), 3), str(r.get("echeance"))))
    return {"dossiers": rows[:500]}


@app.post("/api/chaines/{chaine}/dossiers")
async def chaines_creer(chaine: str, body: dict, user=Depends(auth.require(*CHAINES_ROLES))):
    if chaine not in CHAINES_DEF:
        raise HTTPException(404, "Chaîne inconnue")
    ch = await _chaines()
    return ch.decorer(await _chaine_action(ch.creer(chaine, body.get("donnees") or {}, user)), user)


@app.get("/api/chaines/dossiers/{did}")
async def chaines_dossier(did: str, user=Depends(auth.require(*CHAINES_ROLES))):
    d = await _chaine_dossier(did, user)
    ch = S["chaines"]
    demande = await S["store"].get_approval(d["demande"]) if d.get("demande") else None
    return {"dossier": ch.decorer(d, user), "definition": next(c for c in ch.catalogue(user) if c["id"] == d["chaine"]),
            "demande": {k: demande.get(k) for k in ("id", "status", "title", "signatures", "echeance")} if demande else None}


@app.post("/api/chaines/dossiers/{did}/etapes/{etape}")
async def chaines_avancer(did: str, etape: str, body: dict, user=Depends(auth.require(*CHAINES_ROLES))):
    await _chaine_dossier(did, user)
    ch = S["chaines"]
    return ch.decorer(await _chaine_action(ch.avancer(did, etape, body.get("donnees") or {}, user)), user)


OUVERTURES_ROLES = ("responsable", "direction", "conformite")


@app.get("/api/chaines/ouvertures")
async def chaines_ouvertures_rapport(user=Depends(auth.require(*CHAINES_ROLES))):
    ch = await _chaines()
    r = await ch.dernier_rapport(groupe.filiale_de(user))
    if r and r.get("par") not in ("SOVRA", "Démonstration", user.get("name")):
        r = {**r, "par": "une personne habilitée"}     # jamais le nom d'une personne d'une autre filiale
    peut = bool(set(user.get("roles") or []) & set(OUVERTURES_ROLES)) and not (user.get("service") or user.get("passerelle"))
    return {"dernier": {k: (r or {}).get(k) for k in ("le", "par", "kyc", "recouvrement", "fidelisation", "commandes", "controles", "etats", "courriels",
                                                      "regularisations",
                                                      "ignores", "inactif", "plafond")}
            | {"erreurs": len((r or {}).get("erreurs") or [])} if r else None,
            "parametres": ch.params["ouverture_auto"], "peut_lancer": peut}


@app.post("/api/chaines/ouvertures")
async def chaines_ouvertures_lancer(user=Depends(auth.require(*OUVERTURES_ROLES))):
    """Passage immédiat (sans attendre le prochain cycle). Lecture seule des systèmes de la banque ; dossiers
    ouverts par SOVRA, jamais en double ; aucune étape humaine n'est sautée."""
    if user.get("service") or user.get("passerelle"):
        raise HTTPException(403, "un compte technique ne lance pas les ouvertures automatiques")
    ch = await _chaines()
    # lancement manuel : limité à la filiale active de la personne (connecteurs et revues KYC de sa filiale)
    r = await ch.ouvertures_automatiques(tools.REGISTRY, par=user.get("name"), filiale=groupe.filiale_de(user))
    # le passage couvre toute la plateforme : seuls des volumes reviennent (aucune référence d'une autre filiale)
    if r.get("deja_en_cours"):
        raise HTTPException(409, "un passage d'ouverture automatique est déjà en cours")
    return {k: r.get(k) for k in ("le", "par", "kyc", "recouvrement", "fidelisation", "commandes", "controles", "etats", "courriels",
                                  "regularisations",
                                  "ignores",
                                  "inactif", "plafond")} | \
        {"erreurs": len(r.get("erreurs") or []), "sources": len(r.get("sources") or [])}


# ── Prévision de trésorerie des agences et GAB ───────────────────────────────
TRESORERIE_ROLES = ("responsable", "direction")   # encaisses et calendrier des transports : donnée de sûreté


async def _tresorerie(user, force=False):
    ch = await _chaines()
    r = await S["tresorerie"].points(tools.REGISTRY, groupe.filiale_de(user) if groupe.actif() else None, ch.cal, force,
                                     entrees=await ch.entrees_tresorerie(), cal_de=_cal_de)
    await audit.record("tresorerie.consultation", user.get("name"), None, points=len(r["points"]))
    commandes = {}
    for d in await S["store"].list_objects_filtre("chaine_dossier", ["en_cours", "attente_validation"],
                                                  {"chaine": "approvisionnement"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            commandes[str((d.get("donnees") or {}).get("point_id"))] = {"id": d["did"], "reference": d["reference"],
                                                                         "statut": d["statut"]}
    return r, commandes


@app.get("/api/tresorerie")
async def tresorerie_points(user=Depends(auth.require(*TRESORERIE_ROLES))):
    r, commandes = await _tresorerie(user)
    pts = [{k: v for k, v in a.items() if k not in ("historique", "prevision")}
           | {"commande": commandes.get(a["point_id"]), "solde_prevu_fin": (a["prevision"][-1]["solde"] if a["prevision"] else None)}
           for a in r["points"]]
    return {"points": pts, "erreurs": len(r["erreurs"]), "parametres": r["parametres"],
            "peut_commander": bool(set(user.get("roles") or []) & {"responsable", "direction"})}


@app.get("/api/tresorerie/points/{point_id}")
async def tresorerie_point(point_id: str, user=Depends(auth.require(*TRESORERIE_ROLES))):
    r, commandes = await _tresorerie(user)
    a = next((a for a in r["points"] if a["point_id"] == point_id), None)
    if not a:
        raise HTTPException(404, "Point introuvable")
    return a | {"commande": commandes.get(point_id)}


# ── Contrôle permanent des écritures comptables ──────────────────────────────
CONTROLE_ROLES = ("conformite",)     # fonction de contrôle seule : jamais le service contrôlé (anomalies, saisisseurs)
_CONTROLE_CACHE_S = 600
_CONTROLE_VERROU = asyncio.Lock()     # une seule lecture des journaux à la fois (charge du système comptable)


async def _controle(user, force=False):
    ch = await _chaines()
    f = groupe.filiale_de(user) if groupe.actif() else None
    import time as _t
    async with _CONTROLE_VERROU:
        r = S["controle"].dernier.get(f or "*")
        perime = not r or _t.time() - r.get("_t", 0) > _CONTROLE_CACHE_S
        if (force and not S["controle"].trop_tot(f)) or perime:
            r = await S["controle"].executer(tools.REGISTRY, f, ch.cal, cal_de=_cal_de)
            r["_t"] = _t.time()
    dossiers, rang = {}, {"en_cours": 0, "termine": 1, "abandonne": 2}
    for d in await S["store"].list_objects_filtre("chaine_dossier", egal={"chaine": "controle_comptable"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            ref = (d.get("donnees") or {}).get("reference_anomalie")
            if ref and (ref not in dossiers or rang.get(d["statut"], 3) < rang.get(dossiers[ref]["statut"], 3)):
                dossiers[ref] = {"id": d["did"], "reference": d["reference"], "statut": d["statut"],
                                 "issue": d.get("issue")}
    visibles = [a for a in r["anomalies"] if groupe.dans_filiale_active(user, a.get("filiale"))]
    await audit.record("controle.consultation", user.get("name"), None, ecritures=r["ecritures"],
                       anomalies=len(visibles))
    return {k: v for k, v in r.items() if k not in ("_t", "anomalies", "nostro")} | {
        "nostro": [x for x in r.get("nostro") or [] if groupe.dans_filiale_active(user, x.get("filiale"))],
        "anomalies": [{k: v for k, v in a.items() if k != "mis_en_cause"} | {"dossier": dossiers.get(a["cle"])}
                      for a in visibles],
        "parametres": S["controle"].parametres_publics(),
        "erreurs": len(r.get("erreurs") or []),
        "ouverture_auto": ch.params["ouverture_auto"].get("controle_gravite_min"),
        "peut_ouvrir": "conformite" in set(user.get("roles") or [])}


CREANCES_ROLES = ("conformite", "responsable", "analyste-risque", "direction")   # risques, conformité, direction
_CREANCES_CACHE, _CREANCES_VERROU = {}, asyncio.Lock()


async def _creances_calcul(user, force=False):
    import time as _t
    f = groupe.filiale_de(user) if groupe.actif() else None
    async with _CREANCES_VERROU:
        r = _CREANCES_CACHE.get(f or "*")
        if not r or (force and _t.time() - r["_t"] > 60) or _t.time() - r["_t"] > _CONTROLE_CACHE_S:
            r = await S["creances"].executer(tools.REGISTRY, f, zone_de=_zone_de)
            r["_t"] = _t.time()
            _CREANCES_CACHE[f or "*"] = r
    return r


class _OuvrirCreance(BaseModel):
    cle: str = Field(min_length=5, max_length=200)


@app.post("/api/creances/ouvrir")
async def creances_ouvrir(body: _OuvrirCreance, user=Depends(auth.require("conformite", "responsable"))):
    """Ouverture manuelle du dossier d'un écart CALCULÉ : les données (gestionnaire mis en cause compris) viennent du
    calcul du serveur, jamais du navigateur."""
    r = await _creances_calcul(user)
    a = next((a for a in r["anomalies"] if a["cle"] == body.cle and groupe.dans_filiale_active(user, a.get("filiale"))),
             None)
    if a is None:
        raise HTTPException(404, "écart introuvable ou déjà résolu : actualisez la page")
    from .chaines import CLASSES_CREANCE, DEVISES as _DEV
    donnees = {"titre_dossier": f"{a['libelle']} — crédit {a['credit_id']}"[:160], "regle": a["regle"],
               "gravite": a["gravite"], "constat": a["explication"][:2000], "credit_id": a["credit_id"],
               "client_id": a.get("client_id"),
               "classe_banque": a["classe_banque"] if a.get("classe_banque") in CLASSES_CREANCE else None,
               "classe_proposee": a["classe_proposee"] if a.get("classe_proposee") in CLASSES_CREANCE else None,
               "montant": a.get("montant"), "devise": a.get("devise") if a.get("devise") in _DEV else None,
               "reference_anomalie": a["cle"][:200], "mis_en_cause": ", ".join(a.get("mis_en_cause") or [])[:400]}
    try:
        d = await (await _chaines()).creer("creances", donnees, user, confiance=True)
    except ChaineError as e:
        raise HTTPException(409, str(e))
    return {"id": d["did"], "reference": d["reference"]}


@app.get("/api/creances")
async def creances_etat(force: bool = False, user=Depends(auth.require(*CREANCES_ROLES))):
    """Classement réglementaire et dépréciations minimales du portefeuille, écarts avec la banque, dossiers ouverts."""
    r = await _creances_calcul(user, force)
    dossiers, rang = {}, {"en_cours": 0, "termine": 1, "abandonne": 2}
    for d in await S["store"].list_objects_filtre("chaine_dossier", egal={"chaine": "creances"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            ref = (d.get("donnees") or {}).get("reference_anomalie")
            if ref and (ref not in dossiers or rang.get(d["statut"], 3) < rang.get(dossiers[ref]["statut"], 3)):
                dossiers[ref] = {"id": d["did"], "reference": d["reference"], "statut": d["statut"],
                                 "issue": d.get("issue")}
    visibles = [a for a in r["anomalies"] if groupe.dans_filiale_active(user, a.get("filiale"))]
    await audit.record("creances.consultation", user.get("name"), None, credits=r["credits"], anomalies=len(visibles))
    return {k: v for k, v in r.items() if k not in ("_t", "anomalies", "detail", "par_devise", "erreurs")} | {
        "anomalies": [{k: v for k, v in a.items() if k != "mis_en_cause"} | {"dossier": dossiers.get(a["cle"])}
                      for a in visibles],
        "par_devise": [x for x in r["par_devise"] if groupe.dans_filiale_active(user, x.get("filiale"))],
        "erreurs": r.get("erreurs") or [], "actif": S["creances"].actif,
        "gravite_ouverture": S["creances"].p["gravite_min"]}


LIQUIDITE_ROLES = ("conformite", "responsable", "analyste-risque", "direction")   # trésorerie, risques, direction
_LIQUIDITE_CACHE, _LIQUIDITE_VERROU = {}, asyncio.Lock()


async def _liquidite_calcul(user, force=False):
    import time as _t
    f = groupe.filiale_de(user) if groupe.actif() else None
    async with _LIQUIDITE_VERROU:
        r = _LIQUIDITE_CACHE.get(f or "*")
        if not r or (force and _t.time() - r["_t"] > 60) or _t.time() - r["_t"] > _CONTROLE_CACHE_S:
            r = await S["liquidite"].executer(tools.REGISTRY, f, zone_de=_zone_de, cal=await _cal(), cal_de=_cal_de)
            r["_t"] = _t.time()
            _LIQUIDITE_CACHE[f or "*"] = r
    return r


class _OuvrirLiquidite(BaseModel):
    cle: str = Field(min_length=5, max_length=200)


@app.post("/api/liquidite/ouvrir")
async def liquidite_ouvrir(body: _OuvrirLiquidite, user=Depends(auth.require("conformite", "responsable",
                                                                              "analyste-risque"))):
    """Ouverture manuelle du dossier d'un écart CALCULÉ : les données viennent du calcul du serveur."""
    r = await _liquidite_calcul(user)
    a = next((a for a in r["anomalies"] if a["cle"] == body.cle and groupe.dans_filiale_active(user, a.get("filiale"))),
             None)
    if a is None:
        raise HTTPException(404, "écart introuvable ou déjà résolu : actualisez la page")
    if a.get("cle_historique"):          # déjà suivi sous la clé d'avant la 3.68 (zone seule)
        for d in await S["store"].list_objects_filtre("chaine_dossier", egal={"chaine": "liquidite"}):
            if d.get("did") and _normaliser_filiale(d.get("filiale")) == _normaliser_filiale(a.get("filiale")) \
                    and (d.get("donnees") or {}).get("reference_anomalie") == a["cle_historique"][:200]:
                raise HTTPException(409, f"déjà suivi par le dossier {d.get('reference')}")
    from .chaines import donnees_liquidite
    try:
        d = await (await _chaines()).creer("liquidite", donnees_liquidite(a), user, confiance=True)
    except ChaineError as e:
        raise HTTPException(409, str(e))
    return {"id": d["did"], "reference": d["reference"]}


@app.get("/api/liquidite")
async def liquidite_etat(force: bool = False, user=Depends(auth.require(*LIQUIDITE_ROLES))):
    """Constitution des réserves obligatoires, ratios de liquidité, écarts et dossiers ouverts."""
    r = await _liquidite_calcul(user, force)
    dossiers, rang = {}, {"en_cours": 0, "termine": 1, "abandonne": 2}
    for d in await S["store"].list_objects_filtre("chaine_dossier", egal={"chaine": "liquidite"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            ref = (d.get("donnees") or {}).get("reference_anomalie")
            if ref and (ref not in dossiers or rang.get(d["statut"], 3) < rang.get(dossiers[ref]["statut"], 3)):
                dossiers[ref] = {"id": d["did"], "reference": d["reference"], "statut": d["statut"],
                                 "issue": d.get("issue")}
    visibles = [a for a in r["anomalies"] if groupe.dans_filiale_active(user, a.get("filiale"))]
    await audit.record("liquidite.consultation", user.get("name"), None, anomalies=len(visibles))
    return {"le": r["le"], "date": r["date"], "zones": r["zones"], "parametres": r["parametres"],
            "erreurs": r.get("erreurs") or [], "actif": S["liquidite"].actif,
            "gravite_ouverture": S["liquidite"].p["gravite_min"],
            "filiales": [{k: v for k, v in x.items() if k != "anomalies"} for x in r["filiales"]
                         if groupe.dans_filiale_active(user, x.get("filiale"))],
            # dossier ouvert avant la 3.68 : retrouvé par la clé d'alors (zone seule)
            "anomalies": [a | {"dossier": dossiers.get(a["cle"]) or dossiers.get(a.get("cle_historique"))}
                          for a in visibles]}


GRANDS_RISQUES_ROLES = ("conformite", "responsable", "analyste-risque", "direction")
_GRR_CACHE, _GRR_VERROU = {}, asyncio.Lock()


async def _grands_risques_calcul(user, force=False):
    import time as _t
    f = groupe.filiale_de(user) if groupe.actif() else None
    async with _GRR_VERROU:
        r = _GRR_CACHE.get(f or "*")
        if not r or (force and _t.time() - r["_t"] > 60) or _t.time() - r["_t"] > _CONTROLE_CACHE_S:
            r = await S["grands_risques"].executer(tools.REGISTRY, f, zone_de=_zone_de)
            r["_t"] = _t.time()
            _GRR_CACHE[f or "*"] = r
    return r


class _OuvrirGrandRisque(BaseModel):
    cle: str = Field(min_length=5, max_length=200)


@app.post("/api/grands-risques/ouvrir")
async def grands_risques_ouvrir(body: _OuvrirGrandRisque, user=Depends(auth.require("conformite", "responsable",
                                                                                     "analyste-risque"))):
    """Ouverture manuelle du dossier d'un écart CALCULÉ : les données (gestionnaire mis en cause compris) viennent du
    calcul du serveur."""
    r = await _grands_risques_calcul(user)
    a = next((a for a in r["anomalies"] if a["cle"] == body.cle and groupe.dans_filiale_active(user, a.get("filiale"))),
             None)
    if a is None:
        raise HTTPException(404, "écart introuvable ou déjà résolu : actualisez la page")
    from .chaines import donnees_grands_risques
    try:
        d = await (await _chaines()).creer("grands_risques", donnees_grands_risques(a), user, confiance=True)
    except ChaineError as e:
        raise HTTPException(409, str(e))
    return {"id": d["did"], "reference": d["reference"]}


class _SimulerGrandRisque(BaseModel):
    groupe_id: str | None = Field(default=None, max_length=120)
    contrepartie_id: str | None = Field(default=None, max_length=120)
    montant: float = Field(gt=0, lt=1e16)


@app.post("/api/grands-risques/simuler")
async def grands_risques_simuler(body: _SimulerGrandRisque, user=Depends(auth.require(*GRANDS_RISQUES_ROLES))):
    """Effet d'un nouveau concours (montant RETENU) sur la division des risques du groupe. Ne modifie rien."""
    if not body.groupe_id and not body.contrepartie_id:
        raise HTTPException(422, "groupe ou contrepartie à préciser")
    from .grands_risques import simuler
    r = await _grands_risques_calcul(user)
    f = next((x for x in r["filiales"] if groupe.dans_filiale_active(user, x.get("filiale"))), None)
    if f is None:
        raise HTTPException(404, "aucune donnée de division des risques pour votre filiale")
    res = simuler(f, body.groupe_id, body.contrepartie_id, body.montant)
    await audit.record("grands_risques.simulation", user.get("name"), None, depassement=res.get("depassement"))
    return res


@app.get("/api/grands-risques")
async def grands_risques_etat(force: bool = False, user=Depends(auth.require(*GRANDS_RISQUES_ROLES))):
    """Division des risques : groupes, ratios, marges disponibles, écarts et dossiers ouverts."""
    r = await _grands_risques_calcul(user, force)
    dossiers, rang = {}, {"en_cours": 0, "termine": 1, "abandonne": 2}
    for d in await S["store"].list_objects_filtre("chaine_dossier", egal={"chaine": "grands_risques"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            ref = (d.get("donnees") or {}).get("reference_anomalie")
            if ref and (ref not in dossiers or rang.get(d["statut"], 3) < rang.get(dossiers[ref]["statut"], 3)):
                dossiers[ref] = {"id": d["did"], "reference": d["reference"], "statut": d["statut"],
                                 "issue": d.get("issue")}
    visibles = [a for a in r["anomalies"] if groupe.dans_filiale_active(user, a.get("filiale"))]
    await audit.record("grands_risques.consultation", user.get("name"), None, anomalies=len(visibles))
    return {"le": r["le"], "date": r["date"], "zones": r["zones"], "erreurs": r.get("erreurs") or [],
            "actif": S["grands_risques"].actif, "gravite_ouverture": S["grands_risques"].p["gravite_min"],
            "marge_alerte": S["grands_risques"].p["marge_alerte"],
            "filiales": [{k: v for k, v in x.items() if k not in ("anomalies", "tous_groupes", "rattachement")}
                         for x in r["filiales"] if groupe.dans_filiale_active(user, x.get("filiale"))],
            "anomalies": [{k: v for k, v in a.items() if k != "mis_en_cause"} | {"dossier": dossiers.get(a["cle"])}
                          for a in visibles]}


SOLVABILITE_ROLES = ("conformite", "responsable", "analyste-risque", "direction")
_SOL_CACHE, _SOL_VERROU = {}, asyncio.Lock()


async def _solvabilite_calcul(user, force=False):
    import time as _t
    f = groupe.filiale_de(user) if groupe.actif() else None
    async with _SOL_VERROU:
        r = _SOL_CACHE.get(f or "*")
        if not r or (force and _t.time() - r["_t"] > 60) or _t.time() - r["_t"] > _CONTROLE_CACHE_S:
            r = await S["solvabilite"].executer(tools.REGISTRY, f, zone_de=_zone_de)
            r["_t"] = _t.time()
            _SOL_CACHE[f or "*"] = r
    return r


class _OuvrirSolvabilite(BaseModel):
    cle: str = Field(min_length=5, max_length=200)


@app.post("/api/solvabilite/ouvrir")
async def solvabilite_ouvrir(body: _OuvrirSolvabilite, user=Depends(auth.require("conformite", "responsable",
                                                                                 "analyste-risque"))):
    """Ouverture manuelle du dossier d'un écart CALCULÉ : les données viennent du calcul du serveur."""
    r = await _solvabilite_calcul(user)
    a = next((a for a in r["anomalies"] if a["cle"] == body.cle and groupe.dans_filiale_active(user, a.get("filiale"))),
             None)
    if a is None:
        raise HTTPException(404, "écart introuvable ou déjà résolu : actualisez la page")
    from .chaines import donnees_solvabilite
    try:
        d = await (await _chaines()).creer("solvabilite", donnees_solvabilite(a), user, confiance=True)
    except ChaineError as e:
        raise HTTPException(409, str(e))
    return {"id": d["did"], "reference": d["reference"]}


class _SimulerSolvabilite(BaseModel):
    apr_supplementaire: float = Field(default=0, ge=-1e16, le=1e16)
    variation_fonds_propres: float = Field(default=0, ge=-1e16, le=1e16)
    exposition_supplementaire: float | None = Field(default=None, ge=-1e16, le=1e16)


@app.post("/api/solvabilite/simuler")
async def solvabilite_simuler(body: _SimulerSolvabilite, user=Depends(auth.require(*SOLVABILITE_ROLES))):
    """Effet d'un nouveau concours (actifs pondérés) ou d'une variation des fonds propres sur les ratios. Ne modifie
    rien."""
    from .solvabilite import simuler
    r = await _solvabilite_calcul(user)
    f = next((x for x in r["filiales"] if groupe.dans_filiale_active(user, x.get("filiale"))), None)
    if f is None:
        raise HTTPException(404, "aucune donnée de solvabilité pour votre filiale")
    res = simuler(f, body.apr_supplementaire, body.variation_fonds_propres, body.exposition_supplementaire)
    await audit.record("solvabilite.simulation", user.get("name"), None, sous_minimum=res.get("sous_minimum"))
    return res


@app.get("/api/solvabilite")
async def solvabilite_etat(force: bool = False, user=Depends(auth.require(*SOLVABILITE_ROLES))):
    """Ratios de fonds propres et de levier, coussins, capacité de croissance, écarts et dossiers ouverts."""
    r = await _solvabilite_calcul(user, force)
    dossiers, rang = {}, {"en_cours": 0, "termine": 1, "abandonne": 2}
    for d in await S["store"].list_objects_filtre("chaine_dossier", egal={"chaine": "solvabilite"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            ref = (d.get("donnees") or {}).get("reference_anomalie")
            if ref and (ref not in dossiers or rang.get(d["statut"], 3) < rang.get(dossiers[ref]["statut"], 3)):
                dossiers[ref] = {"id": d["did"], "reference": d["reference"], "statut": d["statut"],
                                 "issue": d.get("issue")}
    visibles = [a for a in r["anomalies"] if groupe.dans_filiale_active(user, a.get("filiale"))]
    await audit.record("solvabilite.consultation", user.get("name"), None, anomalies=len(visibles))
    return {"le": r["le"], "date": r["date"], "zones": r["zones"], "erreurs": r.get("erreurs") or [],
            "actif": S["solvabilite"].actif, "gravite_ouverture": S["solvabilite"].p["gravite_min"],
            "marge_points": S["solvabilite"].p["marge_points"], "horizon_jours": S["solvabilite"].p["horizon_jours"],
            "filiales": [{k: v for k, v in x.items() if k != "anomalies"} for x in r["filiales"]
                         if groupe.dans_filiale_active(user, x.get("filiale"))],
            "anomalies": [a | {"dossier": dossiers.get(a["cle"])} for a in visibles]}


PRUDENTIEL_ROLES = ("direction", "conformite", "responsable", "analyste-risque")
_PRUD_CACHE, _PRUD_VERROU = {}, asyncio.Lock()


async def _prudentiel_resultats(force=False):
    """Résultats des quatre contrôles prudentiels pour TOUTES les filiales de l'instance (filtrés ensuite selon le
    périmètre de chaque personne) ; un contrôle en échec, trop lent ou désactivé est rendu comme tel, jamais comme
    conforme. Les quatre contrôles tournent en parallèle, chacun borné dans le temps."""
    import time as _t
    async with _PRUD_VERROU:
        r = _PRUD_CACHE.get("*")
        if r and not (force and _t.time() - r["_t"] > 60) and _t.time() - r["_t"] <= _CONTROLE_CACHE_S:
            return r
        appels = {"solvabilite": lambda: S["solvabilite"].executer(tools.REGISTRY, None, zone_de=_zone_de),
                  "liquidite": lambda: S["liquidite"].executer(tools.REGISTRY, None, zone_de=_zone_de,
                                                               cal=None, cal_de=_cal_de),
                  "grands_risques": lambda: S["grands_risques"].executer(tools.REGISTRY, None, zone_de=_zone_de),
                  "creances": lambda: S["creances"].executer(tools.REGISTRY, None, zone_de=_zone_de),
                  "change": lambda: S["change"].executer(tools.REGISTRY, None, zone_de=_zone_de),
                  "taux": lambda: S["taux"].executer(tools.REGISTRY, None, zone_de=_zone_de),
                  "operationnel": lambda: S["operationnel"].executer(tools.REGISTRY, None, zone_de=_zone_de),
                  "concentration": lambda: S["concentration"].executer(tools.REGISTRY, None, zone_de=_zone_de),
                  "intrajournalier": lambda: S["intrajournalier"].executer(tools.REGISTRY, None, zone_de=_zone_de),
                  "levier": lambda: S["levier"].executer(tools.REGISTRY, None, zone_de=_zone_de),
                  "coussins": lambda: S["coussins"].executer(tools.REGISTRY, None, zone_de=_zone_de),
                  "parties_liees": lambda: S["parties_liees"].executer(tools.REGISTRY, None, zone_de=_zone_de),
                  "immobilisations": lambda: S["immobilisations"].executer(tools.REGISTRY, None, zone_de=_zone_de),
                  "redressement": lambda: S["redressement"].executer(tools.REGISTRY, None, zone_de=_zone_de)}
        actifs = {d: f for d, f in appels.items() if getattr(S[d], "actif", True)}
        sorties = await asyncio.gather(*(asyncio.wait_for(f(), _PRUD_DELAI_S) for f in actifs.values()),
                                       return_exceptions=True)
        res = {d: "desactive" for d in appels if d not in actifs}
        for d, x in zip(actifs, sorties):
            if isinstance(x, BaseException):
                logging.getLogger("sovra").warning("tableau prudentiel : %s indisponible : %r", d, x)
                x = x if isinstance(x, Exception) else RuntimeError(type(x).__name__)
            res[d] = x
        # risques de change, de taux et opérationnel NON RACCORDÉS (aucune source) : domaines non suivis par cette
        # instance, plutôt qu'« indisponibles » sur chaque filiale après la mise à jour
        for dom in ("change", "taux", "operationnel", "concentration", "intrajournalier", "levier", "coussins", "parties_liees", "immobilisations"):
            c = res.get(dom)
            if isinstance(c, dict) and not c.get("filiales") and all(str(e).startswith("aucune source")
                                                                   for e in c.get("erreurs") or []) \
                    and not c.get("erreurs_filiales"):
                res.pop(dom)
        dossiers = []
        for ch_id in ("solvabilite", "liquidite", "grands_risques", "creances", "change", "taux", "operationnel",
                      "concentration", "intrajournalier", "levier", "coussins", "parties_liees", "immobilisations",
                      "redressement"):
            dossiers += [d for d in await S["store"].list_objects_filtre("chaine_dossier", egal={"chaine": ch_id})
                         if d.get("did") and not d.get("illisible")]
        # plan de redressement : aucun établissement désigné, aucune erreur, aucun dossier en cours → domaine sans
        # objet pour cette instance (ni « conforme » ni « indisponible »)
        c = res.get("redressement")
        if isinstance(c, dict) and not any(f.get("applicable") for f in c.get("filiales") or []) \
                and not c.get("erreurs") and not any(d.get("chaine") == "redressement" and d.get("statut") == "en_cours"
                                                     for d in dossiers):
            res.pop("redressement")
        r = {"_t": _t.time(), "resultats": res, "dossiers": dossiers}
        _PRUD_CACHE["*"] = r
        nouveau = True
    if nouveau:
        await _prudentiel_instantanes(r)
    return r


_PRUD_DELAI_S = 120


def _normaliser_filiale(f):
    return (f or groupe.siege()) if groupe.actif() else f


def _attendues():
    return groupe.locales() if groupe.actif() else []


async def _prudentiel_instantanes(r):
    """Un instantané par filiale et par jour ; ceux de plus de 30 jours sont supprimés (hors du verrou)."""
    from . import prudentiel
    auj = prudentiel.aujourdhui()
    try:
        tout = prudentiel.synthese(r["resultats"], r["dossiers"], auj, lambda f: True, _normaliser_filiale,
                                   _attendues())
        for oid, obj in prudentiel.instantanes(tout):
            await S["store"].put_object(prudentiel.KIND_INSTANTANE, oid, obj)
        anciens = await S["store"].list_objects_filtre(prudentiel.KIND_INSTANTANE,
                                                       au_plus=("date", str(auj - timedelta(days=prudentiel.HISTORIQUE_JOURS))))
        for oid in prudentiel.obsoletes(anciens, auj):
            await S["store"].delete_object(prudentiel.KIND_INSTANTANE, oid)
    except Exception as e:
        logging.getLogger("sovra").warning("tableau prudentiel : instantané non conservé : %s", e)


def _voir(user):
    return lambda f: groupe.peut_voir(user, f)


@app.get("/api/prudentiel")
async def prudentiel_etat(force: bool = False, user=Depends(auth.require(*PRUDENTIEL_ROLES))):
    """Tableau de bord prudentiel : état de chaque domaine par filiale visible, indicateurs clés, écarts, dossiers,
    historique des 30 derniers jours."""
    from . import prudentiel
    r = await _prudentiel_resultats(force)
    auj = prudentiel.aujourdhui()
    s = prudentiel.synthese(r["resultats"], r["dossiers"], auj, _voir(user), _normaliser_filiale, _attendues())
    hist = prudentiel.historique(await S["store"].list_objects_filtre(prudentiel.KIND_INSTANTANE), auj, _voir(user),
                                 _normaliser_filiale)
    await audit.record("prudentiel.consultation", user.get("name"), None, filiales=s["totaux"]["filiales"],
                       alertes=s["totaux"]["domaines_en_alerte"])
    return {**s, "historique": hist, "le": datetime.now(timezone.utc).isoformat(timespec="seconds")}


@app.get("/api/prudentiel/note")
async def prudentiel_note(user=Depends(auth.require(*PRUDENTIEL_ROLES))):
    """Note de situation prudentielle (Markdown) pour le comité des risques : projet à relire, sans chiffre ajouté."""
    from . import prudentiel
    r = await _prudentiel_resultats()
    s = prudentiel.synthese(r["resultats"], r["dossiers"], prudentiel.aujourdhui(), _voir(user), _normaliser_filiale,
                            _attendues())
    banque = (settings.platform().get("brand") or {}).get("name") or "la banque"
    texte = prudentiel.note(s, banque)
    await audit.record("prudentiel.note", user.get("name"), None, filiales=s["totaux"]["filiales"])
    return Response(texte, media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="situation-prudentielle-{s["date"]}.md"'})


# ── Risque de change (positions par devise et position globale) ───────────────────────────────────────────────
CHANGE_ROLES = ("conformite", "responsable", "analyste-risque", "direction")
_CHG_CACHE, _CHG_VERROU = {}, asyncio.Lock()


async def _change_calcul(user, force=False):
    import time as _t
    f = groupe.filiale_de(user) if groupe.actif() else None
    async with _CHG_VERROU:
        r = _CHG_CACHE.get(f or "*")
        if not r or (force and _t.time() - r["_t"] > 60) or _t.time() - r["_t"] > _CONTROLE_CACHE_S:
            r = await S["change"].executer(tools.REGISTRY, f, zone_de=_zone_de)
            r["_t"] = _t.time()
            _CHG_CACHE[f or "*"] = r
    return r


@app.get("/api/change")
async def change_etat(force: bool = False, user=Depends(auth.require(*CHANGE_ROLES))):
    """Positions de change par devise, position globale, limites, historique, écarts et dossiers ouverts."""
    r = await _change_calcul(user, force)
    dossiers, rang = {}, {"en_cours": 0, "termine": 1, "abandonne": 2}
    for d in await S["store"].list_objects_filtre("chaine_dossier", egal={"chaine": "change"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            ref = (d.get("donnees") or {}).get("reference_anomalie")
            if ref and (ref not in dossiers or rang.get(d["statut"], 3) < rang.get(dossiers[ref]["statut"], 3)):
                dossiers[ref] = {"id": d["did"], "reference": d["reference"], "statut": d["statut"],
                                 "issue": d.get("issue")}
    visibles = [a for a in r["anomalies"] if groupe.dans_filiale_active(user, a.get("filiale"))]
    await audit.record("change.consultation", user.get("name"), None, anomalies=len(visibles))
    return {"le": r["le"], "date": r["date"], "zones": r["zones"], "erreurs": r.get("erreurs") or [],
            "actif": S["change"].actif, "gravite_ouverture": S["change"].p["gravite_min"],
            "marge_alerte": S["change"].p["marge_alerte"],
            "filiales": [{k: v for k, v in x.items() if k != "anomalies"} for x in r["filiales"]
                         if groupe.dans_filiale_active(user, x.get("filiale"))],
            "anomalies": [a | {"dossier": dossiers.get(a["cle"])} for a in visibles]}


class _OuvrirChange(BaseModel):
    cle: str = Field(min_length=5, max_length=200)


@app.post("/api/change/ouvrir")
async def change_ouvrir(body: _OuvrirChange, user=Depends(auth.require("conformite", "responsable", "analyste-risque"))):
    """Ouverture manuelle du dossier d'un écart CALCULÉ : les données viennent du calcul du serveur."""
    r = await _change_calcul(user)
    a = next((a for a in r["anomalies"] if a["cle"] == body.cle and groupe.dans_filiale_active(user, a.get("filiale"))),
             None)
    if a is None:
        raise HTTPException(404, "écart introuvable ou déjà résolu : actualisez la page")
    from .chaines import donnees_change
    try:
        d = await (await _chaines()).creer("change", donnees_change(a), user, confiance=True)
    except ChaineError as e:
        raise HTTPException(409, str(e))
    return {"id": d["did"], "reference": d["reference"]}


class _SimulerChange(BaseModel):
    devise: str = Field(min_length=3, max_length=3)
    montant: float = Field(ge=-1e15, le=1e15)


@app.post("/api/change/simuler")
async def change_simuler(body: _SimulerChange, user=Depends(auth.require(*CHANGE_ROLES))):
    """Effet d'une opération de change (achat > 0, vente < 0, montant dans la devise) sur les rapports. Ne modifie
    rien."""
    from .change import simuler
    r = await _change_calcul(user)
    f = next((x for x in r["filiales"] if groupe.dans_filiale_active(user, x.get("filiale"))), None)
    if f is None:
        raise HTTPException(404, "aucune position de change pour votre filiale")
    res = simuler(f, S["change"].regs[f["zone"]], body.devise, body.montant)
    await audit.record("change.simulation", user.get("name"), None, devise=body.devise.upper(), depasse=res.get("depasse"))
    return res


# ── Risque de taux d'intérêt du portefeuille bancaire ─────────────────────────────────────────────────────────
TAUX_ROLES = ("conformite", "responsable", "analyste-risque", "direction")
_TAU_CACHE, _TAU_VERROU = {}, asyncio.Lock()


async def _taux_calcul(user, force=False):
    import time as _t
    f = groupe.filiale_de(user) if groupe.actif() else None
    async with _TAU_VERROU:
        r = _TAU_CACHE.get(f or "*")
        if not r or (force and _t.time() - r["_t"] > 60) or _t.time() - r["_t"] > _CONTROLE_CACHE_S:
            r = await S["taux"].executer(tools.REGISTRY, f, zone_de=_zone_de)
            r["_t"] = _t.time()
            _TAU_CACHE[f or "*"] = r
    return r


@app.get("/api/taux")
async def taux_etat(force: bool = False, user=Depends(auth.require(*TAUX_ROLES))):
    """Impasses de taux, variation de la valeur économique et de la marge d'intérêt sous les six chocs, écarts et
    dossiers ouverts."""
    from .taux import BANDES, SCENARIOS
    r = await _taux_calcul(user, force)
    dossiers, rang = {}, {"en_cours": 0, "termine": 1, "abandonne": 2}
    for d in await S["store"].list_objects_filtre("chaine_dossier", egal={"chaine": "taux"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            ref = (d.get("donnees") or {}).get("reference_anomalie")
            if ref and (ref not in dossiers or rang.get(d["statut"], 3) < rang.get(dossiers[ref]["statut"], 3)):
                dossiers[ref] = {"id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue")}
    # un épisode suivi garde son dossier ouvert d'un arrêté à l'autre (clés mensuelles)
    ouverts_par_regle = {}
    for d in await S["store"].list_objects_filtre("chaine_dossier", ["en_cours", "attente_validation"], {"chaine": "taux"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            x = d.get("donnees") or {}
            ouverts_par_regle[(_normaliser_filiale(d.get("filiale")), x.get("regle"), x.get("objet"))] = {
                "id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue")}
    from .chaines import donnees_taux
    for a in r["anomalies"]:
        if a["cle"] not in dossiers:
            k = (_normaliser_filiale(a.get("filiale")), a["regle"], donnees_taux(a)["objet"])
            if k in ouverts_par_regle:
                dossiers[a["cle"]] = ouverts_par_regle[k]
    visibles = [a for a in r["anomalies"] if groupe.dans_filiale_active(user, a.get("filiale"))]
    await audit.record("taux.consultation", user.get("name"), None, anomalies=len(visibles))
    return {"le": r["le"], "date": r["date"], "erreurs": r.get("erreurs") or [], "actif": S["taux"].actif,
            "marge_alerte": S["taux"].p["marge_alerte"], "bandes": list(BANDES), "scenarios": SCENARIOS,
            "filiales": [{k: v for k, v in x.items() if k != "anomalies"} for x in r["filiales"]
                         if groupe.dans_filiale_active(user, x.get("filiale"))],
            "anomalies": [a | {"dossier": dossiers.get(a["cle"])} for a in visibles]}


class _OuvrirTaux(BaseModel):
    cle: str = Field(min_length=5, max_length=200)


@app.post("/api/taux/ouvrir")
async def taux_ouvrir(body: _OuvrirTaux, user=Depends(auth.require("conformite", "responsable", "analyste-risque"))):
    """Ouverture manuelle du dossier d'un écart CALCULÉ : les données viennent du calcul du serveur."""
    r = await _taux_calcul(user)
    a = next((a for a in r["anomalies"] if a["cle"] == body.cle and groupe.dans_filiale_active(user, a.get("filiale"))),
             None)
    if a is None:
        raise HTTPException(404, "écart introuvable ou déjà résolu : actualisez la page")
    from .chaines import donnees_taux
    donnees = donnees_taux(a)
    for d in await S["store"].list_objects_filtre("chaine_dossier", ["en_cours", "attente_validation"], {"chaine": "taux"}):
        x = d.get("donnees") or {}
        if d.get("did") and _normaliser_filiale(d.get("filiale")) == _normaliser_filiale(a.get("filiale")) \
                and x.get("regle") == donnees["regle"] and x.get("objet") == donnees["objet"]:
            raise HTTPException(409, f"déjà suivi par le dossier {d.get('reference')} (en cours)")
    try:
        d = await (await _chaines()).creer("taux", donnees, user, confiance=True)
    except ChaineError as e:
        raise HTTPException(409, str(e))
    return {"id": d["did"], "reference": d["reference"]}


class _SimulerTaux(BaseModel):
    filiale: str | None = Field(default=None, max_length=80)
    devise: str = Field(min_length=3, max_length=3)
    bande: str = Field(min_length=1, max_length=5)
    montant: float = Field(ge=-1e15, le=1e15)


@app.post("/api/taux/simuler")
async def taux_simuler(body: _SimulerTaux, user=Depends(auth.require(*TAUX_ROLES))):
    """Effet d'une opération sur l'impasse d'une bande (actif ou swap receveur > 0, passif ou swap payeur < 0) sur la
    plus forte perte de valeur économique. Ne modifie rien."""
    from .taux import simuler
    r = await _taux_calcul(user)
    f = next((x for x in r["filiales"] if groupe.dans_filiale_active(user, x.get("filiale"))
              and (body.filiale is None or _normaliser_filiale(x.get("filiale")) == _normaliser_filiale(body.filiale))),
             None)
    if f is None:
        raise HTTPException(404, "aucune impasse de taux pour cette filiale")
    res = simuler(f, S["taux"].reg, body.devise, body.bande, body.montant)
    await audit.record("taux.simulation", user.get("name"), None, devise=body.devise.upper(), depasse=res.get("depasse"))
    return res


# ── Risque opérationnel (exigence de fonds propres, incidents et pertes) ─────────────────────────────────────
OPERATIONNEL_ROLES = ("conformite", "responsable", "analyste-risque", "direction")
_OPE_CACHE, _OPE_VERROU = {}, asyncio.Lock()


async def _operationnel_calcul(user, force=False):
    import time as _t
    f = groupe.filiale_de(user) if groupe.actif() else None
    async with _OPE_VERROU:
        r = _OPE_CACHE.get(f or "*")
        if not r or (force and _t.time() - r["_t"] > 60) or _t.time() - r["_t"] > _CONTROLE_CACHE_S:
            r = await S["operationnel"].executer(tools.REGISTRY, f, zone_de=_zone_de)
            r["_t"] = _t.time()
            _OPE_CACHE[f or "*"] = r
    return r


@app.get("/api/operationnel")
async def operationnel_etat(force: bool = False, user=Depends(auth.require(*OPERATIONNEL_ROLES))):
    """Exigence de fonds propres au titre du risque opérationnel (recalculée et comparée à la déclaration), incidents
    et pertes des douze derniers mois, écarts et dossiers ouverts."""
    from .operationnel import CATEGORIES, LIGNES
    r = await _operationnel_calcul(user, force)
    dossiers, rang = {}, {"en_cours": 0, "termine": 1, "abandonne": 2}
    for d in await S["store"].list_objects_filtre("chaine_dossier", egal={"chaine": "operationnel"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            ref = (d.get("donnees") or {}).get("reference_anomalie")
            if ref and (ref not in dossiers or rang.get(d["statut"], 3) < rang.get(dossiers[ref]["statut"], 3)):
                dossiers[ref] = {"id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue")}
    # un écart d'ensemble suivi garde son dossier ouvert d'une période à l'autre (clés annuelles ou mensuelles)
    ouverts = {}
    for d in await S["store"].list_objects_filtre("chaine_dossier", ["en_cours", "attente_validation"],
                                                  {"chaine": "operationnel"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            x = d.get("donnees") or {}
            ouverts[(_normaliser_filiale(d.get("filiale")), x.get("regle"), x.get("objet"))] = {
                "id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue")}
    from .chaines import donnees_operationnel
    for a in r["anomalies"]:
        if a["cle"] not in dossiers:
            k = (_normaliser_filiale(a.get("filiale")), a["regle"], donnees_operationnel(a)["objet"])
            if k in ouverts:
                dossiers[a["cle"]] = ouverts[k]
    visibles = [a for a in r["anomalies"] if groupe.dans_filiale_active(user, a.get("filiale"))]
    await audit.record("operationnel.consultation", user.get("name"), None, anomalies=len(visibles))
    return {"le": r["le"], "date": r["date"], "erreurs": r.get("erreurs") or [], "actif": S["operationnel"].actif,
            "parametres": {k: S["operationnel"].p[k] for k in ("approche", "seuil_significatif", "seuil_montant",
                                                               "part_exigence", "delai_declaration_jours",
                                                               "delai_cloture_jours", "gravite_min")},
            "categories": CATEGORIES, "lignes": {k: v[0] for k, v in LIGNES.items()},
            "filiales": [{k: v for k, v in x.items() if k != "anomalies"} for x in r["filiales"]
                         if groupe.dans_filiale_active(user, x.get("filiale"))],
            "anomalies": [a | {"dossier": dossiers.get(a["cle"])} for a in visibles]}


class _OuvrirOperationnel(BaseModel):
    cle: str = Field(min_length=5, max_length=200)


@app.post("/api/operationnel/ouvrir")
async def operationnel_ouvrir(body: _OuvrirOperationnel,
                              user=Depends(auth.require("conformite", "responsable", "analyste-risque"))):
    """Ouverture manuelle du dossier d'un écart CALCULÉ : les données viennent du calcul du serveur."""
    r = await _operationnel_calcul(user)
    a = next((a for a in r["anomalies"] if a["cle"] == body.cle and groupe.dans_filiale_active(user, a.get("filiale"))),
             None)
    if a is None:
        raise HTTPException(404, "écart introuvable ou déjà résolu : actualisez la page")
    from .chaines import donnees_operationnel
    donnees = donnees_operationnel(a)
    for d in await S["store"].list_objects_filtre("chaine_dossier", ["en_cours", "attente_validation"],
                                                  {"chaine": "operationnel"}):
        x = d.get("donnees") or {}
        if d.get("did") and _normaliser_filiale(d.get("filiale")) == _normaliser_filiale(a.get("filiale")) \
                and x.get("regle") == donnees["regle"] and x.get("objet") == donnees["objet"]:
            raise HTTPException(409, f"déjà suivi par le dossier {d.get('reference')} (en cours)")
    try:
        d = await (await _chaines()).creer("operationnel", donnees, user, confiance=True)
    except ChaineError as e:
        raise HTTPException(409, str(e))
    return {"id": d["did"], "reference": d["reference"]}


class _SimulerOperationnel(BaseModel):
    filiale: str | None = Field(default=None, max_length=80)
    montant: float = Field(gt=0, le=1e15)


@app.post("/api/operationnel/simuler")
async def operationnel_simuler(body: _SimulerOperationnel, user=Depends(auth.require(*OPERATIONNEL_ROLES))):
    """Effet d'une nouvelle perte opérationnelle sur les pertes des douze derniers mois rapportées à l'exigence et sur
    le ratio de solvabilité total. Ne modifie rien."""
    from .operationnel import simuler
    r = await _operationnel_calcul(user)
    f = next((x for x in r["filiales"] if groupe.dans_filiale_active(user, x.get("filiale"))
              and (body.filiale is None or _normaliser_filiale(x.get("filiale")) == _normaliser_filiale(body.filiale))),
             None)
    if f is None:
        raise HTTPException(404, "aucun suivi du risque opérationnel pour cette filiale")
    res = simuler(f, body.montant)
    await audit.record("operationnel.simulation", user.get("name"), None, depasse=res.get("depasse"))
    return res

# ── Concentration sectorielle et géographique du portefeuille ─────────────────────────────────────
CONCENTRATION_ROLES = ("conformite", "responsable", "analyste-risque", "direction")
_CON_CACHE, _CON_VERROU = {}, asyncio.Lock()


async def _concentration_calcul(user, force=False):
    import time as _t
    f = groupe.filiale_de(user) if groupe.actif() else None
    async with _CON_VERROU:
        r = _CON_CACHE.get(f or "*")
        if not r or (force and _t.time() - r["_t"] > 60) or _t.time() - r["_t"] > _CONTROLE_CACHE_S:
            r = await S["concentration"].executer(tools.REGISTRY, f, zone_de=_zone_de)
            r["_t"] = _t.time()
            _CON_CACHE[f or "*"] = r
    return r


@app.get("/api/concentration")
async def concentration_etat(force: bool = False, user=Depends(auth.require(*CONCENTRATION_ROLES))):
    """Encours par secteur et par zone, parts, indices de concentration, limites internes, historique, écarts et
    dossiers ouverts."""
    r = await _concentration_calcul(user, force)
    dossiers, rang = {}, {"en_cours": 0, "termine": 1, "abandonne": 2}
    for d in await S["store"].list_objects_filtre("chaine_dossier", egal={"chaine": "concentration"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            ref = (d.get("donnees") or {}).get("reference_anomalie")
            if ref and (ref not in dossiers or rang.get(d["statut"], 3) < rang.get(dossiers[ref]["statut"], 3)):
                dossiers[ref] = {"id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue")}
    # un écart d'ensemble suivi garde son dossier ouvert d'une période à l'autre (clés annuelles ou mensuelles)
    ouverts = {}
    for d in await S["store"].list_objects_filtre("chaine_dossier", ["en_cours", "attente_validation"],
                                                  {"chaine": "concentration"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            x = d.get("donnees") or {}
            ouverts[(_normaliser_filiale(d.get("filiale")), x.get("regle"), x.get("objet"))] = {
                "id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue")}
    from .chaines import donnees_concentration
    for a in r["anomalies"]:
        if a["cle"] not in dossiers:
            k = (_normaliser_filiale(a.get("filiale")), a["regle"], donnees_concentration(a)["objet"])
            if k in ouverts:
                dossiers[a["cle"]] = ouverts[k]
    visibles = [a for a in r["anomalies"] if groupe.dans_filiale_active(user, a.get("filiale"))]
    await audit.record("concentration.consultation", user.get("name"), None, anomalies=len(visibles))
    return {"le": r["le"], "date": r["date"], "erreurs": r.get("erreurs") or [], "actif": S["concentration"].actif,
            "marge_alerte": S["concentration"].p["marge_alerte"],
            "filiales": [{k: v for k, v in x.items() if k != "anomalies"} for x in r["filiales"]
                         if groupe.dans_filiale_active(user, x.get("filiale"))],
            "anomalies": [a | {"dossier": dossiers.get(a["cle"])} for a in visibles]}


class _OuvrirConcentration(BaseModel):
    cle: str = Field(min_length=5, max_length=200)


@app.post("/api/concentration/ouvrir")
async def concentration_ouvrir(body: _OuvrirConcentration,
                              user=Depends(auth.require("conformite", "responsable", "analyste-risque"))):
    """Ouverture manuelle du dossier d'un écart CALCULÉ : les données viennent du calcul du serveur."""
    r = await _concentration_calcul(user)
    a = next((a for a in r["anomalies"] if a["cle"] == body.cle and groupe.dans_filiale_active(user, a.get("filiale"))),
             None)
    if a is None:
        raise HTTPException(404, "écart introuvable ou déjà résolu : actualisez la page")
    from .chaines import donnees_concentration
    donnees = donnees_concentration(a)
    for d in await S["store"].list_objects_filtre("chaine_dossier", ["en_cours", "attente_validation"],
                                                  {"chaine": "concentration"}):
        x = d.get("donnees") or {}
        if d.get("did") and _normaliser_filiale(d.get("filiale")) == _normaliser_filiale(a.get("filiale")) \
                and x.get("regle") == donnees["regle"] and x.get("objet") == donnees["objet"]:
            raise HTTPException(409, f"déjà suivi par le dossier {d.get('reference')} (en cours)")
    try:
        d = await (await _chaines()).creer("concentration", donnees, user, confiance=True)
    except ChaineError as e:
        raise HTTPException(409, str(e))
    return {"id": d["did"], "reference": d["reference"]}


class _SimulerConcentration(BaseModel):
    filiale: str | None = Field(default=None, max_length=80)
    secteur: str = Field(min_length=1, max_length=80)
    montant: float = Field(gt=0, le=1e15)


@app.post("/api/concentration/simuler")
async def concentration_simuler(body: _SimulerConcentration, user=Depends(auth.require(*CONCENTRATION_ROLES))):
    """Effet d'un nouveau concours dans un secteur sur sa part et sur l'indice de concentration. Ne modifie rien."""
    from .concentration import simuler
    r = await _concentration_calcul(user)
    f = next((x for x in r["filiales"] if groupe.dans_filiale_active(user, x.get("filiale"))
              and (body.filiale is None or _normaliser_filiale(x.get("filiale")) == _normaliser_filiale(body.filiale))),
             None)
    if f is None:
        raise HTTPException(404, "aucun encours sectoriel pour cette filiale")
    res = simuler(f, S["concentration"].regs[f["zone"]], body.secteur, body.montant)
    await audit.record("concentration.simulation", user.get("name"), None, depasse=res.get("depasse"))
    return res

# ── Ratio de levier (exposition recalculée par composante) ─────────────────────────────────────
LEVIER_ROLES = ("conformite", "responsable", "analyste-risque", "direction")
_LEV_CACHE, _LEV_VERROU = {}, asyncio.Lock()


async def _levier_calcul(user, force=False):
    import time as _t
    f = groupe.filiale_de(user) if groupe.actif() else None
    async with _LEV_VERROU:
        r = _LEV_CACHE.get(f or "*")
        if not r or (force and _t.time() - r["_t"] > 60) or _t.time() - r["_t"] > _CONTROLE_CACHE_S:
            r = await S["levier"].executer(tools.REGISTRY, f, zone_de=_zone_de)
            r["_t"] = _t.time()
            _LEV_CACHE[f or "*"] = r
    return r


@app.get("/api/levier")
async def levier_etat(force: bool = False, user=Depends(auth.require(*LEVIER_ROLES))):
    """Exposition de levier recalculée par composante, comparée à l'exposition déclarée, ratio recalculé, capacité de
    croissance, historique, écarts et dossiers ouverts."""
    r = await _levier_calcul(user, force)
    dossiers, rang = {}, {"en_cours": 0, "termine": 1, "abandonne": 2}
    for d in await S["store"].list_objects_filtre("chaine_dossier", egal={"chaine": "levier"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            ref = (d.get("donnees") or {}).get("reference_anomalie")
            if ref and (ref not in dossiers or rang.get(d["statut"], 3) < rang.get(dossiers[ref]["statut"], 3)):
                dossiers[ref] = {"id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue")}
    # un écart d'ensemble suivi garde son dossier ouvert d'une période à l'autre (clés annuelles ou mensuelles)
    ouverts = {}
    for d in await S["store"].list_objects_filtre("chaine_dossier", ["en_cours", "attente_validation"],
                                                  {"chaine": "levier"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            x = d.get("donnees") or {}
            ouverts[(_normaliser_filiale(d.get("filiale")), x.get("regle"), x.get("objet"))] = {
                "id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue")}
    from .chaines import donnees_levier
    for a in r["anomalies"]:
        if a["cle"] not in dossiers:
            k = (_normaliser_filiale(a.get("filiale")), a["regle"], donnees_levier(a)["objet"])
            if k in ouverts:
                dossiers[a["cle"]] = ouverts[k]
    visibles = [a for a in r["anomalies"] if groupe.dans_filiale_active(user, a.get("filiale"))]
    await audit.record("levier.consultation", user.get("name"), None, anomalies=len(visibles))
    return {"le": r["le"], "date": r["date"], "erreurs": r.get("erreurs") or [], "actif": S["levier"].actif,
            "parametres": {k: S["levier"].p[k] for k in ("marge_points", "tolerance", "croissance_ecart", "gravite_min")},
            "filiales": [{k: v for k, v in x.items() if k != "anomalies"} for x in r["filiales"]
                         if groupe.dans_filiale_active(user, x.get("filiale"))],
            "anomalies": [a | {"dossier": dossiers.get(a["cle"])} for a in visibles]}


class _OuvrirLevier(BaseModel):
    cle: str = Field(min_length=5, max_length=200)


@app.post("/api/levier/ouvrir")
async def levier_ouvrir(body: _OuvrirLevier,
                              user=Depends(auth.require("conformite", "responsable", "analyste-risque"))):
    """Ouverture manuelle du dossier d'un écart CALCULÉ : les données viennent du calcul du serveur."""
    r = await _levier_calcul(user)
    a = next((a for a in r["anomalies"] if a["cle"] == body.cle and groupe.dans_filiale_active(user, a.get("filiale"))),
             None)
    if a is None:
        raise HTTPException(404, "écart introuvable ou déjà résolu : actualisez la page")
    from .chaines import donnees_levier
    donnees = donnees_levier(a)
    for d in await S["store"].list_objects_filtre("chaine_dossier", ["en_cours", "attente_validation"],
                                                  {"chaine": "levier"}):
        x = d.get("donnees") or {}
        if d.get("did") and _normaliser_filiale(d.get("filiale")) == _normaliser_filiale(a.get("filiale")) \
                and x.get("regle") == donnees["regle"] and x.get("objet") == donnees["objet"]:
            raise HTTPException(409, f"déjà suivi par le dossier {d.get('reference')} (en cours)")
    try:
        d = await (await _chaines()).creer("levier", donnees, user, confiance=True)
    except ChaineError as e:
        raise HTTPException(409, str(e))
    return {"id": d["did"], "reference": d["reference"]}


class _SimulerLevier(BaseModel):
    filiale: str | None = Field(default=None, max_length=80)
    exposition: float = Field(default=0.0, ge=0, le=1e16)
    facteur_conversion: float = Field(default=1.0, ge=0, le=1)
    variation_fonds_propres: float = Field(default=0.0, ge=-1e15, le=1e15)


@app.post("/api/levier/simuler")
async def levier_simuler(body: _SimulerLevier, user=Depends(auth.require(*LEVIER_ROLES))):
    """Effet d'une exposition nouvelle et d'une variation des fonds propres de base sur le ratio de levier recalculé.
    Ne modifie rien."""
    from .levier import simuler
    r = await _levier_calcul(user)
    f = next((x for x in r["filiales"] if groupe.dans_filiale_active(user, x.get("filiale"))
              and (body.filiale is None or _normaliser_filiale(x.get("filiale")) == _normaliser_filiale(body.filiale))),
             None)
    if f is None:
        raise HTTPException(404, "aucun contrôle du levier pour cette filiale")
    res = simuler(f, body.exposition, body.facteur_conversion, body.variation_fonds_propres)
    await audit.record("levier.simulation", user.get("name"), None, sous_minimum=res.get("sous_minimum"))
    return res


# ── Immobilisations et participations (limites, biens issus du recouvrement, couverture) ─────────────────────────────────────
IMMOBILISATIONS_ROLES = ("conformite", "responsable", "analyste-risque", "direction")
_IMM_CACHE, _IMM_VERROU = {}, asyncio.Lock()


async def _immobilisations_calcul(user, force=False):
    import time as _t
    f = groupe.filiale_de(user) if groupe.actif() else None
    async with _IMM_VERROU:
        r = _IMM_CACHE.get(f or "*")
        if not r or (force and _t.time() - r["_t"] > 60) or _t.time() - r["_t"] > _CONTROLE_CACHE_S:
            r = await S["immobilisations"].executer(tools.REGISTRY, f, zone_de=_zone_de)
            r["_t"] = _t.time()
            _IMM_CACHE[f or "*"] = r
    return r


@app.get("/api/immobilisations")
async def immobilisations_etat(force: bool = False, user=Depends(auth.require(*IMMOBILISATIONS_ROLES))):
    """Immobilisations et participations : limites, excédents et déduction des fonds propres, biens issus du
    recouvrement, couverture (CEMAC), inventaire par code interne, historique, écarts et dossiers."""
    r = await _immobilisations_calcul(user, force)
    dossiers, rang = {}, {"en_cours": 0, "termine": 1, "abandonne": 2}
    for d in await S["store"].list_objects_filtre("chaine_dossier", egal={"chaine": "immobilisations"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            ref = (d.get("donnees") or {}).get("reference_anomalie")
            if ref and (ref not in dossiers or rang.get(d["statut"], 3) < rang.get(dossiers[ref]["statut"], 3)):
                dossiers[ref] = {"id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue")}
    # un écart d'ensemble suivi garde son dossier ouvert d'une période à l'autre (clés annuelles ou mensuelles)
    ouverts = {}
    for d in await S["store"].list_objects_filtre("chaine_dossier", ["en_cours", "attente_validation"],
                                                  {"chaine": "immobilisations"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            x = d.get("donnees") or {}
            ouverts[(_normaliser_filiale(d.get("filiale")), x.get("regle"), x.get("objet"))] = {
                "id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue")}
    from .chaines import donnees_immobilisations
    for a in r["anomalies"]:
        if a["cle"] not in dossiers:
            k = (_normaliser_filiale(a.get("filiale")), a["regle"], donnees_immobilisations(a)["objet"])
            if k in ouverts:
                dossiers[a["cle"]] = ouverts[k]
    visibles = [a for a in r["anomalies"] if groupe.dans_filiale_active(user, a.get("filiale"))]
    await audit.record("immobilisations.consultation", user.get("name"), None, anomalies=len(visibles))
    return {"le": r["le"], "date": r["date"], "erreurs": r.get("erreurs") or [], "actif": S["immobilisations"].actif,
            "parametres": {k: S["immobilisations"].p[k] for k in ("marge_points", "preavis_recouvrement_jours", "gravite_min")},
            # l'inventaire brut et les fonds propres gardés pour la simulation restent côté serveur
            "filiales": [{k: v for k, v in x.items() if k != "anomalies" and not k.startswith("_")} for x in r["filiales"]
                         if groupe.dans_filiale_active(user, x.get("filiale"))],
            "anomalies": [a | {"dossier": dossiers.get(a["cle"])} for a in visibles]}


class _OuvrirImmobilisations(BaseModel):
    cle: str = Field(min_length=5, max_length=200)


@app.post("/api/immobilisations/ouvrir")
async def immobilisations_ouvrir(body: _OuvrirImmobilisations,
                              user=Depends(auth.require("conformite", "responsable", "analyste-risque"))):
    """Ouverture manuelle du dossier d'un écart CALCULÉ : les données viennent du calcul du serveur."""
    r = await _immobilisations_calcul(user)
    a = next((a for a in r["anomalies"] if a["cle"] == body.cle and groupe.dans_filiale_active(user, a.get("filiale"))),
             None)
    if a is None:
        raise HTTPException(404, "écart introuvable ou déjà résolu : actualisez la page")
    from .chaines import donnees_immobilisations
    donnees = donnees_immobilisations(a)
    for d in await S["store"].list_objects_filtre("chaine_dossier", ["en_cours", "attente_validation"],
                                                  {"chaine": "immobilisations"}):
        x = d.get("donnees") or {}
        if d.get("did") and _normaliser_filiale(d.get("filiale")) == _normaliser_filiale(a.get("filiale")) \
                and x.get("regle") == donnees["regle"] and x.get("objet") == donnees["objet"]:
            raise HTTPException(409, f"déjà suivi par le dossier {d.get('reference')} (en cours)")
    try:
        d = await (await _chaines()).creer("immobilisations", donnees, user, confiance=True)
    except ChaineError as e:
        raise HTTPException(409, str(e))
    return {"id": d["did"], "reference": d["reference"]}


class _SimulerImmobilisations(BaseModel):
    filiale: str | None = Field(default=None, max_length=80)
    montant: float = Field(gt=0, le=1e15)
    type: str = Field(default="participation", max_length=40)
    entite: str = Field(default="commerciale", max_length=40)
    part_capital: float | None = Field(default=None, ge=0, le=1)


@app.post("/api/immobilisations/simuler")
async def immobilisations_simuler(body: _SimulerImmobilisations, user=Depends(auth.require(*IMMOBILISATIONS_ROLES))):
    """Effet d'une nouvelle participation ou d'un nouvel immeuble sur les limites et la déduction. Ne modifie rien."""
    from .immobilisations import simuler
    r = await _immobilisations_calcul(user)
    f = next((x for x in r["filiales"] if groupe.dans_filiale_active(user, x.get("filiale"))
              and (body.filiale is None or _normaliser_filiale(x.get("filiale")) == _normaliser_filiale(body.filiale))),
             None)
    if f is None:
        raise HTTPException(404, "aucun calcul des immobilisations pour cette filiale")
    res = simuler(f, S["immobilisations"].regs[f["zone"]], body.montant, body.type, body.entite, body.part_capital)
    await audit.record("immobilisations.simulation", user.get("name"), None, possible=res.get("possible"))
    return res


# ── Plan de redressement des établissements d'importance systémique (CEMAC, R-2018/03) ─────────────────────────────────────
REDRESSEMENT_ROLES = ("conformite", "responsable", "analyste-risque", "direction")
_RED_CACHE, _RED_VERROU = {}, asyncio.Lock()


async def _redressement_calcul(user, force=False):
    import time as _t
    f = groupe.filiale_de(user) if groupe.actif() else None
    async with _RED_VERROU:
        r = _RED_CACHE.get(f or "*")
        if not r or (force and _t.time() - r["_t"] > 60) or _t.time() - r["_t"] > _CONTROLE_CACHE_S:
            r = await S["redressement"].executer(tools.REGISTRY, f, zone_de=_zone_de)
            r["_t"] = _t.time()
            _RED_CACHE[f or "*"] = r
    return r


@app.get("/api/redressement")
async def redressement_etat(force: bool = False, user=Depends(auth.require(*REDRESSEMENT_ROLES))):
    """Plan de redressement d'un établissement d'importance systémique : désignation, échéances du 1er mars, plan
    adopté et ses rubriques, décision du Secrétariat général, mise en œuvre et comptes rendus, écarts et dossiers."""
    r = await _redressement_calcul(user, force)
    dossiers, rang = {}, {"en_cours": 0, "termine": 1, "abandonne": 2}
    for d in await S["store"].list_objects_filtre("chaine_dossier", egal={"chaine": "redressement"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            ref = (d.get("donnees") or {}).get("reference_anomalie")
            if ref and (ref not in dossiers or rang.get(d["statut"], 3) < rang.get(dossiers[ref]["statut"], 3)):
                dossiers[ref] = {"id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue")}
    # un écart d'ensemble suivi garde son dossier ouvert d'une période à l'autre (clés annuelles ou mensuelles)
    ouverts = {}
    for d in await S["store"].list_objects_filtre("chaine_dossier", ["en_cours", "attente_validation"],
                                                  {"chaine": "redressement"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            x = d.get("donnees") or {}
            ouverts[(_normaliser_filiale(d.get("filiale")), x.get("regle"), x.get("objet"))] = {
                "id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue")}
    from .chaines import donnees_redressement
    for a in r["anomalies"]:
        if a["cle"] not in dossiers:
            k = (_normaliser_filiale(a.get("filiale")), a["regle"], donnees_redressement(a)["objet"])
            if k in ouverts:
                dossiers[a["cle"]] = ouverts[k]
    visibles = [a for a in r["anomalies"] if groupe.dans_filiale_active(user, a.get("filiale"))]
    await audit.record("redressement.consultation", user.get("name"), None, anomalies=len(visibles))
    return {"le": r["le"], "date": r["date"], "erreurs": r.get("erreurs") or [], "actif": S["redressement"].actif,
            "parametres": {k: S["redressement"].p[k] for k in ("preavis_jours", "delai_rapport_jours", "gravite_min")},
            "filiales": [{k: v for k, v in x.items() if k != "anomalies" and not k.startswith("_")} for x in r["filiales"]
                         if groupe.dans_filiale_active(user, x.get("filiale"))],
            "anomalies": [a | {"dossier": dossiers.get(a["cle"])} for a in visibles]}


class _OuvrirRedressement(BaseModel):
    cle: str = Field(min_length=5, max_length=200)


@app.post("/api/redressement/ouvrir")
async def redressement_ouvrir(body: _OuvrirRedressement,
                              user=Depends(auth.require("conformite", "responsable", "analyste-risque"))):
    """Ouverture manuelle du dossier d'un écart CALCULÉ : les données viennent du calcul du serveur."""
    r = await _redressement_calcul(user)
    a = next((a for a in r["anomalies"] if a["cle"] == body.cle and groupe.dans_filiale_active(user, a.get("filiale"))),
             None)
    if a is None:
        raise HTTPException(404, "écart introuvable ou déjà résolu : actualisez la page")
    from .chaines import donnees_redressement
    donnees = donnees_redressement(a)
    for d in await S["store"].list_objects_filtre("chaine_dossier", ["en_cours", "attente_validation"],
                                                  {"chaine": "redressement"}):
        x = d.get("donnees") or {}
        if d.get("did") and _normaliser_filiale(d.get("filiale")) == _normaliser_filiale(a.get("filiale")) \
                and x.get("regle") == donnees["regle"] and x.get("objet") == donnees["objet"]:
            raise HTTPException(409, f"déjà suivi par le dossier {d.get('reference')} (en cours)")
    try:
        d = await (await _chaines()).creer("redressement", donnees, user, confiance=True)
    except ChaineError as e:
        raise HTTPException(409, str(e))
    return {"id": d["did"], "reference": d["reference"]}


# ── Cyberincidents majeurs : délais de notification (UMOA, circulaire n° 011-2026/CB/CS) ─────────────────────────────────────
CYBER_ROLES = ("conformite", "responsable", "analyste-risque", "direction")
_CYB_CACHE, _CYB_VERROU = {}, asyncio.Lock()


async def _cyber_calcul(user, force=False):
    import time as _t
    f = groupe.filiale_de(user) if groupe.actif() else None
    async with _CYB_VERROU:
        r = _CYB_CACHE.get(f or "*")
        # délais en heures : cache court (une minute), recalcul forcé possible toutes les dix secondes
        if not r or (force and _t.time() - r["_t"] > 10) or _t.time() - r["_t"] > 60:
            r = await S["cyberincidents"].executer(tools.REGISTRY, f, zone_de=_zone_de)
            r["_t"] = _t.time()
            _CYB_CACHE[f or "*"] = r
    return r


@app.get("/api/cyberincidents")
async def cyberincidents_etat(force: bool = False, user=Depends(auth.require(*CYBER_ROLES))):
    """Cyberincidents majeurs : incidents du registre, échéance et état de chaque étape de notification, écarts et
    dossiers. SOVRA ne notifie rien lui-même."""
    r = await _cyber_calcul(user, force)
    dossiers, rang = {}, {"en_cours": 0, "termine": 1, "abandonne": 2}
    for d in await S["store"].list_objects_filtre("chaine_dossier", egal={"chaine": "cyberincident"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            ref = (d.get("donnees") or {}).get("reference_anomalie")
            if ref and (ref not in dossiers or rang.get(d["statut"], 3) < rang.get(dossiers[ref]["statut"], 3)):
                dossiers[ref] = {"id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue")}
    # un écart d'ensemble suivi garde son dossier ouvert d'une période à l'autre (clés annuelles ou mensuelles)
    ouverts = {}
    for d in await S["store"].list_objects_filtre("chaine_dossier", ["en_cours", "attente_validation"],
                                                  {"chaine": "cyberincident"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            x = d.get("donnees") or {}
            ouverts[(_normaliser_filiale(d.get("filiale")), x.get("objet"))] = {
                "id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue")}
    from .chaines import donnees_cyberincident
    for a in r["anomalies"]:
        if a["cle"] not in dossiers:
            k = (_normaliser_filiale(a.get("filiale")), donnees_cyberincident(a)["objet"])
            if k in ouverts:
                dossiers[a["cle"]] = ouverts[k]
    visibles = [a for a in r["anomalies"] if groupe.dans_filiale_active(user, a.get("filiale"))]
    await audit.record("cyberincidents.consultation", user.get("name"), None, anomalies=len(visibles))
    return {"le": r["le"], "erreurs": r.get("erreurs") or [], "actif": S["cyberincidents"].actif,
            "parametres": {k: S["cyberincidents"].p[k] for k in ("gravite_min", "imminence_pct", "fuseau")},
            "filiales": [{k: v for k, v in x.items() if k != "anomalies" and not k.startswith("_")} for x in r["filiales"]
                         if groupe.dans_filiale_active(user, x.get("filiale"))],
            "anomalies": [a | {"dossier": dossiers.get(a["cle"])} for a in visibles]}


class _OuvrirCyberincident(BaseModel):
    cle: str = Field(min_length=5, max_length=200)


@app.post("/api/cyberincidents/ouvrir")
async def cyberincidents_ouvrir(body: _OuvrirCyberincident,
                              user=Depends(auth.require("conformite", "responsable", "analyste-risque"))):
    """Ouverture manuelle du dossier d'un écart CALCULÉ : les données viennent du calcul du serveur."""
    r = await _cyber_calcul(user)
    a = next((a for a in r["anomalies"] if a["cle"] == body.cle and groupe.dans_filiale_active(user, a.get("filiale"))),
             None)
    if a is None:
        raise HTTPException(404, "écart introuvable ou déjà résolu : actualisez la page")
    from .chaines import donnees_cyberincident
    donnees = donnees_cyberincident(a)
    for d in await S["store"].list_objects_filtre("chaine_dossier", ["en_cours", "attente_validation"],
                                                  {"chaine": "cyberincident"}):
        x = d.get("donnees") or {}
        if d.get("did") and _normaliser_filiale(d.get("filiale")) == _normaliser_filiale(a.get("filiale")) \
                and (x.get("objet") == donnees["objet"] or x.get("reference_anomalie") == donnees["reference_anomalie"]):
            raise HTTPException(409, f"déjà suivi par le dossier {d.get('reference')} (en cours)")
    try:
        d = await (await _chaines()).creer("cyberincident", donnees, user, confiance=True)
    except ChaineError as e:
        raise HTTPException(409, str(e))
    return {"id": d["did"], "reference": d["reference"]}


# ── Plan de mise en conformité cybersécurité (UMOA, circulaire n° 011-2026/CB/CS) ─────────────────────────────────────
CYS_ROLES = ("conformite", "responsable", "analyste-risque", "direction")
_CYS_CACHE, _CYS_VERROU = {}, asyncio.Lock()


async def _cys_calcul(user, force=False):
    import time as _t
    f = groupe.filiale_de(user) if groupe.actif() else None
    async with _CYS_VERROU:
        r = _CYS_CACHE.get(f or "*")
        # échéances en jours : cache de cinq minutes, recalcul forcé possible toutes les dix secondes
        if not r or (force and _t.time() - r["_t"] > 10) or _t.time() - r["_t"] > 300:
            r = await S["cybersecurite"].executer(tools.REGISTRY, f, zone_de=_zone_de)
            r["_t"] = _t.time()
            _CYS_CACHE[f or "*"] = r
    return r


@app.get("/api/cybersecurite")
async def cybersecurite_etat(force: bool = False, user=Depends(auth.require(*CYS_ROLES))):
    """Plan de cybersécurité : jalons (bilan, comptes rendus, tests, restauration, RSSI), actions de correction, écarts
    et dossiers. SOVRA ne remet rien lui-même à la Commission Bancaire."""
    r = await _cys_calcul(user, force)
    dossiers, rang = {}, {"en_cours": 0, "termine": 1, "abandonne": 2}
    for d in await S["store"].list_objects_filtre("chaine_dossier", egal={"chaine": "cybersecurite"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            ref = (d.get("donnees") or {}).get("reference_anomalie")
            if ref and (ref not in dossiers or rang.get(d["statut"], 3) < rang.get(dossiers[ref]["statut"], 3)):
                dossiers[ref] = {"id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue")}
    # un écart d'ensemble suivi garde son dossier ouvert d'une période à l'autre (clés annuelles ou mensuelles)
    ouverts = {}
    for d in await S["store"].list_objects_filtre("chaine_dossier", ["en_cours", "attente_validation"],
                                                  {"chaine": "cybersecurite"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            x = d.get("donnees") or {}
            ouverts[(_normaliser_filiale(d.get("filiale")), x.get("objet"))] = {
                "id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue")}
    from .chaines import donnees_cybersecurite
    for a in r["anomalies"]:
        if a["cle"] not in dossiers:
            k = (_normaliser_filiale(a.get("filiale")), donnees_cybersecurite(a)["objet"])
            if k in ouverts:
                dossiers[a["cle"]] = ouverts[k]
    visibles = [a for a in r["anomalies"] if groupe.dans_filiale_active(user, a.get("filiale"))]
    await audit.record("cybersecurite.consultation", user.get("name"), None, anomalies=len(visibles))
    return {"le": r["le"], "erreurs": r.get("erreurs") or [], "actif": S["cybersecurite"].actif,
            "parametres": {k: S["cybersecurite"].p[k] for k in ("gravite_min", "imminence_jours", "rapport_trimestriel_delai_jours")},
            "filiales": [{k: v for k, v in x.items() if k != "anomalies" and not k.startswith("_")} for x in r["filiales"]
                         if groupe.dans_filiale_active(user, x.get("filiale"))],
            "anomalies": [a | {"dossier": dossiers.get(a["cle"])} for a in visibles]}


class _OuvrirCybersecurite(BaseModel):
    cle: str = Field(min_length=5, max_length=200)


@app.post("/api/cybersecurite/ouvrir")
async def cybersecurite_ouvrir(body: _OuvrirCybersecurite,
                              user=Depends(auth.require("conformite", "responsable", "analyste-risque"))):
    """Ouverture manuelle du dossier d'un écart CALCULÉ : les données viennent du calcul du serveur."""
    r = await _cys_calcul(user)
    a = next((a for a in r["anomalies"] if a["cle"] == body.cle and groupe.dans_filiale_active(user, a.get("filiale"))),
             None)
    if a is None:
        raise HTTPException(404, "écart introuvable ou déjà résolu : actualisez la page")
    from .chaines import donnees_cybersecurite
    donnees = donnees_cybersecurite(a)
    for d in await S["store"].list_objects_filtre("chaine_dossier", ["en_cours", "attente_validation"],
                                                  {"chaine": "cybersecurite"}):
        x = d.get("donnees") or {}
        if d.get("did") and _normaliser_filiale(d.get("filiale")) == _normaliser_filiale(a.get("filiale")) \
                and (x.get("objet") == donnees["objet"] or x.get("reference_anomalie") == donnees["reference_anomalie"]):
            raise HTTPException(409, f"déjà suivi par le dossier {d.get('reference')} (en cours)")
    try:
        d = await (await _chaines()).creer("cybersecurite", donnees, user, confiance=True)
    except ChaineError as e:
        raise HTTPException(409, str(e))
    return {"id": d["did"], "reference": d["reference"]}


# ── Administrateurs et dirigeants : quota, dérogations, profils (UMOA, circulaire n° 001-2026/CB/CS) ─────────────────────────────────────
DIR_ROLES = ("conformite", "responsable", "direction")
_DIR_CACHE, _DIR_VERROU = {}, asyncio.Lock()


async def _dir_calcul(user, force=False):
    import time as _t
    f = groupe.filiale_de(user) if groupe.actif() else None
    async with _DIR_VERROU:
        r = _DIR_CACHE.get(f or "*")
        # échéances en jours : cache de cinq minutes, recalcul forcé possible toutes les dix secondes
        if not r or (force and _t.time() - r["_t"] > 10) or _t.time() - r["_t"] > 300:
            r = await S["dirigeants"].executer(tools.REGISTRY, f, zone_de=_zone_de, cal_de=_cal_de)
            r["_t"] = _t.time()
            _DIR_CACHE[f or "*"] = r
    return r


@app.get("/api/dirigeants")
async def dirigeants_etat(force: bool = False, user=Depends(auth.require(*DIR_ROLES))):
    """Administrateurs et dirigeants : composition des organes (part de ressortissants, projections), personnes par
    CODE INTERNE, écarts et dossiers. SOVRA ne notifie ni ne nomme personne lui-même."""
    r = await _dir_calcul(user, force)
    dossiers, rang = {}, {"en_cours": 0, "termine": 1, "abandonne": 2}
    for d in await S["store"].list_objects_filtre("chaine_dossier", egal={"chaine": "dirigeants"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            ref = (d.get("donnees") or {}).get("reference_anomalie")
            if ref and (ref not in dossiers or rang.get(d["statut"], 3) < rang.get(dossiers[ref]["statut"], 3)):
                dossiers[ref] = {"id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue")}
    # un écart d'ensemble suivi garde son dossier ouvert d'une période à l'autre (clés annuelles ou mensuelles)
    ouverts = {}
    for d in await S["store"].list_objects_filtre("chaine_dossier", ["en_cours", "attente_validation"],
                                                  {"chaine": "dirigeants"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            x = d.get("donnees") or {}
            ouverts[(_normaliser_filiale(d.get("filiale")), x.get("objet"))] = {
                "id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue")}
    from .chaines import donnees_dirigeants
    for a in r["anomalies"]:
        if a["cle"] not in dossiers:
            k = (_normaliser_filiale(a.get("filiale")), donnees_dirigeants(a)["objet"])
            if k in ouverts:
                dossiers[a["cle"]] = ouverts[k]
    visibles = [a for a in r["anomalies"] if groupe.dans_filiale_active(user, a.get("filiale"))]
    await audit.record("dirigeants.consultation", user.get("name"), None, anomalies=len(visibles))
    return {"le": r["le"], "erreurs": r.get("erreurs") or [], "actif": S["dirigeants"].actif,
            "parametres": {k: S["dirigeants"].p[k] for k in ("gravite_min", "anticipation_jours", "imminence_jours", "quota_pct")},
            "filiales": [{k: v for k, v in x.items() if k != "anomalies" and not k.startswith("_")} for x in r["filiales"]
                         if groupe.dans_filiale_active(user, x.get("filiale"))],
            "anomalies": [a | {"dossier": dossiers.get(a["cle"])} for a in visibles]}


class _OuvrirDirigeants(BaseModel):
    cle: str = Field(min_length=5, max_length=200)


@app.post("/api/dirigeants/ouvrir")
async def dirigeants_ouvrir(body: _OuvrirDirigeants,
                            user=Depends(auth.require("conformite", "responsable"))):
    """Ouverture manuelle du dossier d'un écart CALCULÉ : les données viennent du calcul du serveur."""
    r = await _dir_calcul(user)
    a = next((a for a in r["anomalies"] if a["cle"] == body.cle and groupe.dans_filiale_active(user, a.get("filiale"))),
             None)
    if a is None:
        raise HTTPException(404, "écart introuvable ou déjà résolu : actualisez la page")
    from .chaines import donnees_dirigeants
    donnees = donnees_dirigeants(a)
    for d in await S["store"].list_objects_filtre("chaine_dossier", ["en_cours", "attente_validation"],
                                                  {"chaine": "dirigeants"}):
        x = d.get("donnees") or {}
        if d.get("did") and _normaliser_filiale(d.get("filiale")) == _normaliser_filiale(a.get("filiale")) \
                and (x.get("objet") == donnees["objet"] or x.get("reference_anomalie") == donnees["reference_anomalie"]):
            raise HTTPException(409, f"déjà suivi par le dossier {d.get('reference')} (en cours)")
    try:
        d = await (await _chaines()).creer("dirigeants", donnees, user, confiance=True)
    except ChaineError as e:
        raise HTTPException(409, str(e))
    return {"id": d["did"], "reference": d["reference"]}


# ── Réclamations clients : plafonds réglementaires et suivi (UMOA, circulaire n° 005-2026/CB/CS) ─────────────────────────
RECLAMATIONS_ROLES = ("conformite", "responsable", "direction")


@app.get("/api/reclamations/suivi")
async def reclamations_suivi(user=Depends(auth.require(*RECLAMATIONS_ROLES))):
    """Suivi des réclamations par filiale : réponses en retard sur le plafond réglementaire, échéances proches, accusés
    de réception manquants ou tardifs, taux de réponse dans les délais sur douze mois. Aucune donnée personnelle servie
    (référence du dossier, catégorie, dates)."""
    from . import reclamations as R
    from .chaines import _aujourdhui, now_iso as _maintenant
    ch = await _chaines()
    p = R.valider({k: v for k, v in ch.cfg("reclamation").items() if k in R.PLAFONDS})
    ds = [{**d, "filiale": _normaliser_filiale(d.get("filiale"))}
          for d in await S["store"].list_objects_filtre("chaine_dossier", egal={"chaine": "reclamation"})
          if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale"))]
    filiales = R.suivi(ds, _aujourdhui(), p)
    for f in filiales:
        f["zone"] = await _zone_de(f["filiale"])
    zones = {f["zone"] for f in filiales} or {await _zone_de(groupe.filiale_de(user) if groupe.actif() else None)}
    await audit.record("reclamations.suivi", user.get("name"), None, dossiers=len(ds))
    return {"le": _maintenant(), "zone": zones.pop() if len(zones) == 1 else "mixte", "plafonds": p, "texte": R.TEXTE, "source": R.SOURCE, "source_accuse": R.SOURCE_ACCUSE,
            "delais_internes": ch.cfg("reclamation", "delais_reponse_jours"), "imminence_jours": R.IMMINENCE_JOURS,
            "filiales": filiales,
            "anomalies": sorted((a for f in filiales for a in f["anomalies"]),
                                key=lambda a: (-R.GRAVITES.index(a["gravite"]), str(a.get("filiale") or ""), a["reference"] or ""))}


async def _rapports_reclamations(user, periode):
    from . import reclamations as R
    if len(periode) > 10:
        raise HTTPException(422, "période : AAAA, AAAA-S1, AAAA-T2 ou AAAA-MM")
    from .chaines import _aujourdhui
    ch = await _chaines()
    # filiale NORMALISÉE (un dossier d'avant le mode groupe, sans filiale, appartient au siège) : jamais deux colonnes
    # qui se recouvrent
    ds = [{**d, "filiale": _normaliser_filiale(d.get("filiale"))}
          for d in await S["store"].list_objects_filtre("chaine_dossier", egal={"chaine": "reclamation"})
          if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale"))]
    filiales = sorted({d["filiale"] for d in ds}, key=lambda f: str(f or "")) or \
        [_normaliser_filiale(groupe.filiale_de(user)) if groupe.actif() else None]
    auj = _aujourdhui()
    try:
        rapports = [R.rapport(ds, periode, auj, f) for f in filiales]
    except ValueError as e:
        raise HTTPException(422, str(e))
    choisie = ch.cfg("reclamation").get("reporting_periodicite")
    for r in rapports:
        z = await _zone_de(r["filiale"])
        r["zone"] = z
        r["periodicite"] = choisie or R.PERIODICITE_PAR_ZONE.get(z)
        r["periodicite_source"] = ("périodicité fixée par la banque (chaines.reclamation.reporting_periodicite)"
                                   if choisie else R.SOURCE_PERIODICITE.get(z, ""))
    return rapports, len(ds)


@app.get("/api/reclamations/rapport")
async def reclamations_rapport(periode: str,
                               user=Depends(auth.require(*RECLAMATIONS_ROLES))):
    """Rapport périodique des réclamations pour le superviseur, par filiale, sans donnée personnelle. SOVRA prépare le
    tableau ; la banque le contrôle et le remet."""
    from . import reclamations as R
    from .chaines import _aujourdhui
    rapports, n = await _rapports_reclamations(user, periode)
    await audit.record("reclamations.rapport", user.get("name"), None, periode=periode, dossiers=n)
    auj = _aujourdhui()
    return {"periode": R.normaliser_periode(periode), "rapports": rapports,
            "periodes_suggerees": {nature: R.derniere_periode_close(nature, auj) for nature in R.PERIODICITES}}


@app.get("/api/reclamations/rapport.csv")
async def reclamations_rapport_csv(periode: str,
                                   user=Depends(auth.require(*RECLAMATIONS_ROLES))):
    from . import reclamations as R
    rapports, n = await _rapports_reclamations(user, periode)
    await audit.record("reclamations.rapport_export", user.get("name"), None, periode=periode, dossiers=n)
    nom = "reclamations-" + "".join(c for c in periode if c.isalnum() or c == "-") + ".csv"
    return Response(R.en_csv(rapports), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{nom}"'})


# ── Déclarations de soupçon et gel des avoirs : délais de transmission (UMOA, CEMAC) ─────────────────────────────────────
LBCFT_ROLES = ("conformite", "direction")
KIND_ATTESTATION = "lbcft_attestation"


async def _lbcft_elements(user):
    """Éléments du suivi, par filiale, préparés par le SERVEUR : références seulement (aucune identité servie)."""
    fil = _normaliser_filiale
    plafond = 200_000
    atts = [o for o in await S["store"].list_objects_filtre(KIND_ATTESTATION)
            if groupe.dans_filiale_active(user, o.get("filiale"))]
    par_cible = {}
    for o in atts:
        par_cible.setdefault(o.get("cible"), []).append(o)
    decls = [a for a in await S["store"].list_approvals()
             if a.get("kind") == "declaration_soupcon" and groupe.dans_filiale_active(user, a.get("filiale"))]
    out, tronques = {}, []

    def b(f):
        return out.setdefault(fil(f), {"declarations": [], "dossiers_declares": [], "alertes_sanctions": [],
                                       "tronques": tronques})
    transmises_par_dossier = {o.get("cible") for o in atts if o.get("type") == "transmission_dossier"}
    for a in decls:
        lst = par_cible.get(a["id"]) or []
        tr = next((o for o in lst if o.get("type") == "transmission"), None)
        dossier = (a.get("payload") or {}).get("dossier_id")
        if tr and a.get("status") == "approuvee" and dossier:
            transmises_par_dossier.add(dossier)
        # alertes du dossier : utiles seulement après une transmission (compléments)
        alertes = ([x.get("created_at") for x in await S["store"].alerts_for_case(dossier)]
                   if dossier and tr and a.get("status") == "approuvee" else [])
        # référence servie seulement pour la surveillance (référence d'opération) ; sinon l'identifiant de la demande
        ref = (a.get("payload") or {}).get("reference") if a.get("assistant") == "surveillance" or \
            a.get("requested_by_id") == "service:surveillance" else None
        b(a.get("filiale"))["declarations"].append({
            "id": a["id"], "reference": str(ref)[:60] if ref else None, "dossier_id": dossier,
            "statut": a.get("status"), "cree_le": str(a.get("created_at") or ""), "decide_le": str(a.get("decided_at") or ""),
            "transmission": {"le": tr["le"], "reference": tr.get("reference")} if tr else None,
            "complements": [{"le": o["le"]} for o in lst if o.get("type") == "complement"],
            "alertes_apres": [str(t) for t in alertes]})
    cas = await S["store"].list_cases(statut="clos", limit=plafond)
    if len(cas) >= plafond:
        tronques.append("dossiers clos")
    for c in cas:
        if c.get("qualification") == "soupcon_declare" and groupe.dans_filiale_active(user, c.get("filiale")):
            b(c.get("filiale"))["dossiers_declares"].append({"id": c["id"], "clos_le": str(c.get("clos_le") or ""),
                                                            "transmission_attestee": c["id"] in transmises_par_dossier})
    alertes = await S["store"].list_alerts(limit=plafond)
    if len(alertes) >= plafond:
        tronques.append("alertes")
    for al in alertes:
        if (al.get("details") or {}).get("sanctions") and groupe.dans_filiale_active(user, al.get("filiale")):
            lst = par_cible.get(al["id"]) or []
            b(al.get("filiale"))["alertes_sanctions"].append({
                "id": al["id"], "reference": al.get("reference"), "cree_le": str(al.get("created_at") or ""),
                "gels": [o.get("le") for o in lst if o.get("type") == "gel"],
                "homonymies": [{"par": o.get("par"), "confirme_par": o.get("confirme_par"), "confirme_le": o.get("confirme_le")}
                               for o in lst if o.get("type") == "homonymie"]})
    if not out:
        b(groupe.filiale_de(user) if groupe.actif() else None)
    return out


_LBCFT_VU = {}


@app.get("/api/lbcft")
async def lbcft_etat(user=Depends(auth.require(*LBCFT_ROLES))):
    """Déclarations de soupçon et gel des avoirs : délais de transmission à la CENTIF ou à l'ANIF, compléments, gel ou
    levée d'homonymie attestés. CONFIDENTIEL : références seulement ; SOVRA ne transmet rien."""
    from . import lbcft
    from datetime import datetime as _dt, timezone as _tz
    p = S.get("lbcft_p") or lbcft.valider_parametres({})
    maintenant = _dt.now(_tz.utc)
    if not S.get("lbcft_actif", True):
        return {"le": maintenant.isoformat(timespec="seconds"), "actif": False, "filiales": [], "anomalies": [],
                "parametres": {"decision_alerte_heures": p["decision_alerte_heures"]}}
    filiales = []
    for f, el in sorted((await _lbcft_elements(user)).items(), key=lambda kv: str(kv[0] or "")):
        z = await _zone_de(f)
        r = lbcft.analyser(el, p, maintenant, z if z in ("umoa", "cemac") else "umoa")
        for a in r["anomalies"]:
            a["filiale"] = f
            a["cle"] = f"{f}:{a['cle']}" if f else a["cle"]
        filiales.append({"filiale": f, **r})
    # consultation journalisée une fois par quart d'heure et par personne (la page se rafraîchit chaque minute)
    qui = groupe.identite(user) or user.get("name")
    if maintenant.timestamp() - _LBCFT_VU.get(qui, 0) > 900:
        _LBCFT_VU[qui] = maintenant.timestamp()
        await audit.record("lbcft.consultation", user.get("name"), None, filiales=len(filiales))
    anomalies = sorted((a for f in filiales for a in f["anomalies"]),
                       key=lambda a: (-lbcft.GRAVITES.index(a["gravite"]), a["cle"]))
    return {"le": maintenant.isoformat(timespec="seconds"), "actif": True, "filiales": filiales, "anomalies": anomalies,
            "parametres": {"decision_alerte_heures": p["decision_alerte_heures"]}}


class _Attestation(BaseModel):
    type: str = Field(min_length=3, max_length=30)
    cible: str = Field(min_length=3, max_length=80)
    le: str | None = Field(default=None, max_length=40)
    reference: str | None = Field(default=None, max_length=80)
    motif: str | None = Field(default=None, max_length=2000)


@app.post("/api/lbcft/attestation")
async def lbcft_attestation(body: _Attestation, user=Depends(auth.require("conformite"))):
    """Attestation par la conformité : transmission d'une déclaration décidée, complément, gel des avoirs, levée
    d'homonymie (confirmée par une SECONDE personne). Horodatage avec fuseau obligatoire, jamais deviné."""
    from . import lbcft
    from datetime import datetime as _dt, timezone as _tz
    if body.type not in lbcft.TYPES_ATTESTATION:
        raise HTTPException(422, "type : transmission, complement, gel, homonymie, homonymie_confirmation ou "
                                 "transmission_dossier")
    maintenant = _dt.now(_tz.utc)
    qui = groupe.identite(user)
    if not qui:
        raise HTTPException(403, "identité de la personne indéterminée : attestation refusée (séparation des tâches)")
    existantes = sorted((o for o in await S["store"].list_objects_filtre(KIND_ATTESTATION) if o.get("cible") == body.cible),
                        key=lambda o: str(o.get("cree_le") or ""))
    plancher = None
    if body.type == "transmission_dossier":
        c = await S["store"].get_case(body.cible)
        if not c or not groupe.dans_filiale_active(user, c.get("filiale")):
            raise HTTPException(404, "dossier d'enquête introuvable")
        if c.get("statut") != "clos" or c.get("qualification") != "soupcon_declare":
            raise HTTPException(409, "rattachement réservé aux dossiers clos « soupçon déclaré »")
        if any(o.get("type") == "transmission_dossier" for o in existantes):
            raise HTTPException(409, "transmission déjà attestée pour ce dossier")
        depuis, filiale = None, c.get("filiale")
    elif body.type in ("transmission", "complement"):
        a = await S["store"].get_approval(body.cible)
        if not a or a.get("kind") != "declaration_soupcon" or not groupe.dans_filiale_active(user, a.get("filiale")):
            raise HTTPException(404, "déclaration introuvable")
        if a.get("status") != "approuvee":
            raise HTTPException(409, "déclaration non décidée : la transmission suit une décision approuvée à quatre yeux")
        depuis = lbcft.instant(str(a.get("decided_at") or ""))
        filiale = a.get("filiale")
        if body.type == "transmission" and any(o.get("type") == "transmission" for o in existantes):
            raise HTTPException(409, "transmission déjà attestée")
        trans = next((o for o in existantes if o.get("type") == "transmission"), None)
        if body.type == "complement" and not trans:
            raise HTTPException(409, "complément sans transmission attestée de la déclaration")
        if body.type == "complement":
            plancher = lbcft.instant(trans.get("le") or "")      # un complément suit la transmission
    else:
        al = await S["store"].get_alert(body.cible)
        if not al or not (al.get("details") or {}).get("sanctions") or not groupe.dans_filiale_active(user, al.get("filiale")):
            raise HTTPException(404, "alerte de correspondance avec une liste de sanctions introuvable")
        # un gel déjà en place (ordre antérieur) peut précéder l'alerte ; la levée d'homonymie, elle, la suit
        depuis = None if body.type == "gel" else lbcft.instant(str(al.get("created_at") or ""))
        filiale = al.get("filiale")
        if body.type == "homonymie" and any(o.get("type") == "homonymie" and not o.get("confirme_par") for o in existantes):
            raise HTTPException(409, "une levée d'homonymie attend déjà sa confirmation")
    t = None
    if body.type != "homonymie_confirmation":
        if body.type in ("transmission", "complement", "gel", "transmission_dossier") or body.le:
            t = lbcft.instant(body.le or "")
            if t is None:
                raise HTTPException(422, "date et heure ISO 8601 AVEC fuseau obligatoires (jamais devinées)")
            if t > maintenant + timedelta(minutes=5):
                raise HTTPException(422, "date future : saisir la date réelle")
            if depuis and t < depuis:
                raise HTTPException(422, "date antérieure à la décision ou à l'alerte")
            if plancher and t < plancher:
                raise HTTPException(422, "complément daté avant la transmission de la déclaration")
        if body.type in ("transmission", "complement", "gel", "transmission_dossier") and len((body.reference or "").strip()) < 3:
            raise HTTPException(422, "référence obligatoire (accusé de réception, numéro de déclaration, ordre de gel)")
        if body.type == "homonymie" and len((body.motif or "").strip()) < 40:
            raise HTTPException(422, "motif de la levée d'homonymie obligatoire (40 caractères au moins)")
        donnees = {
            "type": body.type, "cible": body.cible, "le": t.isoformat() if t else None,
            "reference": (body.reference or "").strip()[:80] or None, "motif": (body.motif or "").strip()[:2000] or None,
            "par": user.get("name"), "par_id": qui, "filiale": filiale, "cree_le": maintenant.isoformat()}
        if body.type in ("transmission", "transmission_dossier"):
            # identifiant DÉTERMINISTE : deux attestations simultanées n'en créent jamais deux
            if not await S["store"].create_object_if_absent(KIND_ATTESTATION, f"{body.type}_{body.cible}", donnees):
                raise HTTPException(409, "transmission déjà attestée")
        else:
            await S["store"].put_object(KIND_ATTESTATION, new_id("lbc_"), donnees)
    else:
        h = next((o for o in existantes if o.get("type") == "homonymie" and not o.get("confirme_par")), None)
        if not h:
            raise HTTPException(409, "aucune levée d'homonymie en attente de confirmation")
        if not h.get("par_id") or h.get("par_id") == qui:
            raise HTTPException(403, "séparation des tâches : la confirmation revient à une autre personne")
        oid = h["id"]
        h2 = {k: v for k, v in h.items() if k not in ("id", "owner", "created_at", "updated_at")}
        h2.update(confirme_par=user.get("name"), confirme_par_id=qui, confirme_le=maintenant.isoformat())
        await S["store"].put_object(KIND_ATTESTATION, oid, h2)
    await audit.record("lbcft.attestation", user.get("name"), body.cible, type=body.type,
                       empreinte_reference=audit.fp(body.reference or ""))
    return {"ok": True}



# ── Fournisseurs dépendants et significatifs : déclaration annuelle (UMOA, circulaire n° 001-2026/CB/CS) ─────────────────────────────────────
FOURN_ROLES = ("conformite", "responsable", "direction")
KIND_REMISE_FOURN = "fournisseurs_remise"
_FOURN_CACHE, _FOURN_VERROU = {}, asyncio.Lock()
_FOURN_GRAVITES = ("normale", "elevee", "critique")


async def _fournisseurs_remises(user):
    return {(_normaliser_filiale(o.get("filiale")), o.get("exercice")): o
            for o in await S["store"].list_objects_filtre(KIND_REMISE_FOURN)
            if groupe.dans_filiale_active(user, o.get("filiale")) and isinstance(o.get("exercice"), int)}


async def _fournisseurs_calcul(user, exercice, force=False):
    import time as _t
    f = groupe.filiale_de(user) if groupe.actif() else None
    cle = (f or "*", exercice)
    async with _FOURN_VERROU:
        r = _FOURN_CACHE.get(cle)
        if not r or (force and _t.time() - r["_t"] > 10) or _t.time() - r["_t"] > 300:
            r = await S["fournisseurs"].executer(tools.REGISTRY, f, exercice=exercice, zone_de=_zone_de,
                                                 remises=await _fournisseurs_remises(user))
            r["_t"] = _t.time()
            _FOURN_CACHE[cle] = r
    return r


def _fournisseurs_exercice(exercice):
    from datetime import datetime as _dt, timezone as _tz
    an = _dt.now(_tz.utc).year
    if exercice is None:
        return an - 1
    if not an - 5 <= exercice <= an:
        raise HTTPException(422, f"exercice : entre {an - 5} et {an}")
    return exercice


@app.get("/api/fournisseurs")
async def fournisseurs_etat(exercice: int | None = None, force: bool = False, user=Depends(auth.require(*FOURN_ROLES))):
    """Fournisseurs dépendants et significatifs : classement de l'exercice (codes fournisseurs), tableau de la
    déclaration annuelle et suivi de sa remise. SOVRA ne déclare rien lui-même."""
    ex = _fournisseurs_exercice(exercice)
    r = await _fournisseurs_calcul(user, ex, force)
    await audit.record("fournisseurs.consultation", user.get("name"), None, exercice=ex)
    return {"le": r["le"], "exercice": ex, "erreurs": r.get("erreurs") or [], "actif": S["fournisseurs"].actif,
            "parametres": {k: S["fournisseurs"].p[k] for k in ("seuil_dependance_pct", "seuil_significatif_pct",
                                                              "devise", "echeance", "imminence_jours")},
            "filiales": [{k: v for k, v in x.items() if k != "a_declarer"} | {"a_declarer": len(x.get("a_declarer") or [])}
                         for x in r["filiales"]],
            "anomalies": sorted(r["anomalies"], key=lambda a: (-_FOURN_GRAVITES.index(a["gravite"]), a["cle"]))}


@app.get("/api/fournisseurs/declaration.csv")
async def fournisseurs_csv(exercice: int | None = None, user=Depends(auth.require(*FOURN_ROLES))):
    """Tableau des fournisseurs à déclarer (CSV ; séparateur point-virgule, formules neutralisées)."""
    from . import fournisseurs as F
    ex = _fournisseurs_exercice(exercice)
    r = await _fournisseurs_calcul(user, ex)
    lignes = [x for x in r["filiales"] if x.get("applicable")]
    if not lignes:
        raise HTTPException(404, "aucune filiale UMOA : déclaration non suivie")
    corps = "".join(F.en_csv(x) if i == 0 else F.en_csv(x).lstrip("\ufeff").split("\r\n", 1)[1]
                    for i, x in enumerate(lignes))
    await audit.record("fournisseurs.export", user.get("name"), None, exercice=ex)
    return Response(corps, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="fournisseurs-{ex}.csv"'})


class _RemiseFournisseurs(BaseModel):
    exercice: int
    le: str
    reference: str


@app.post("/api/fournisseurs/remise")
async def fournisseurs_remise(body: _RemiseFournisseurs, user=Depends(auth.require("conformite"))):
    """Remise de la déclaration annuelle attestée par la conformité (date AAAA-MM-JJ, référence de l'accusé) ; une
    seule par filiale et par exercice. SOVRA ne transmet rien."""
    from datetime import date as _d, datetime as _dt, timezone as _tz
    from . import fournisseurs as F
    ex = _fournisseurs_exercice(body.exercice)
    qui = groupe.identite(user)
    if not qui:
        raise HTTPException(403, "identité de la personne indéterminée : attestation refusée")
    le = F._date(body.le)
    if le is None:
        raise HTTPException(422, "date de remise : AAAA-MM-JJ (jamais devinée)")
    if le > _dt.now(_tz.utc).date() or le <= _d(ex, 12, 31):
        raise HTTPException(422, "date de remise : ni future, ni avant la clôture de l'exercice déclaré")
    ref = (body.reference or "").strip()
    if len(ref) < 3:
        raise HTTPException(422, "référence obligatoire (accusé de réception de la Commission Bancaire)")
    f = _normaliser_filiale(groupe.filiale_de(user) if groupe.actif() else None)
    oid = f"remise_{f or 'banque'}_{ex}"
    donnees = {"filiale": f, "exercice": ex, "le": le.isoformat(), "reference": ref[:80], "par": user.get("name"),
               "par_id": qui, "cree_le": _dt.now(_tz.utc).isoformat()}
    if not await S["store"].create_object_if_absent(KIND_REMISE_FOURN, oid, donnees):
        raise HTTPException(409, "remise déjà attestée pour cet exercice")
    _FOURN_CACHE.clear()
    await audit.record("fournisseurs.remise", user.get("name"), None, exercice=ex, empreinte_reference=audit.fp(ref))
    return {"ok": True}


# ── Pénalités de retard de transmission (UMOA, Instruction BCEAO n° 026-12-2026) ─────────────────────────────────────
PENAL_ROLES = ("conformite", "responsable", "direction")
KIND_MISE = "penalite_mise_en_demeure"
KIND_NOTIF = "penalite_notification"


def _penal_filiale(user):
    return _normaliser_filiale(groupe.filiale_de(user)) if groupe.actif() else None


async def _penal_etat(user):
    from . import obligations, penalites as P
    f = _penal_filiale(user)
    zone = await _zone_de(f)
    auj = obligations.today()
    # filiale réécrite sur la filiale active normalisée : un enregistrement antérieur au mode groupe (None) se
    # rapproche des échéances du calendrier et des notifications de la même filiale
    mises = [{**m, "filiale": f} for m in await S["store"].list_objects_filtre(KIND_MISE)
             if _normaliser_filiale(m.get("filiale")) == f]
    notifs = [{**n, "filiale": f} for n in await S["store"].list_objects_filtre(KIND_NOTIF)
              if _normaliser_filiale(n.get("filiale")) == f]
    objets = {o.get("id"): o for o in await S["store"].list_objects(obligations.KIND, 500) if o.get("actif", True)}
    cal_f = await _cal_de(f)
    evts = obligations.evenements(list(objets.values()), [(f, zone, cal_f)], auj - timedelta(days=400), auj,
                                  groupe.actif(), auj)
    retards = [e for e in evts if e["statut"] == "en_retard"]
    trans, a_confirmer = {}, set()
    for m in mises:
        o = objets.get(m.get("obligation"))
        if o and m.get("periode"):
            fait = obligations._realisations(o, f).get(m["periode"])
            if fait:
                d = P._date(str(fait.get("date_remise") or "")[:10])
                if d:
                    trans[(m["obligation"], m["periode"], f)] = d
                else:
                    a_confirmer.add((m["obligation"], m["periode"], f))
    r = P.analyser(mises, notifs, retards, S["penalites"], auj, zone if zone in ("umoa", "cemac") else "umoa", trans,
                   a_confirmer)
    r["echeances"] = [{"obligation": e["obligation"], "periode": e["periode"], "libelle": e["libelle"],
                       "echeance": e["echeance"]} for e in evts if e["statut"] in ("en_retard", "fait")][-200:]
    return r, f


@app.get("/api/penalites")
async def penalites_etat(user=Depends(auth.require(*PENAL_ROLES))):
    """Mises en demeure, pénalités estimées jour par jour et mois par mois, notifications mensuelles rapprochées,
    autorisations de prélèvement et exposition des échéances en retard. SOVRA ne paie ni n'autorise rien."""
    r, f = await _penal_etat(user)
    await audit.record("penalites.consultation", user.get("name"), None)
    gr = ("normale", "elevee", "critique")
    r["anomalies"] = sorted(r["anomalies"], key=lambda a: (-gr.index(a["gravite"]), a["cle"]))
    return {**r, "filiale": f, "le": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def _penal_jour(v, quoi):
    from . import penalites as P
    d = P._date(v or "")
    if d is None:
        raise HTTPException(422, f"{quoi} : AAAA-MM-JJ (jamais devinée)")
    return d


def _penal_qui(user):
    qui = groupe.identite(user)
    if not qui:
        raise HTTPException(403, "identité de la personne indéterminée : attestation refusée")
    return qui


def _penal_ref(v, quoi="référence"):
    ref = (v or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._/-]{2,79}", ref):
        raise HTTPException(422, f"{quoi} : 3 à 80 caractères (lettres, chiffres, espace, . _ / -)")
    return ref


class _MiseEnDemeure(BaseModel):
    reference: str
    document: str = Field(min_length=3, max_length=160)
    recue_le: str
    date_limite: str
    obligation: str | None = Field(default=None, max_length=120)
    periode: str | None = Field(default=None, max_length=7)


@app.post("/api/penalites/mise-en-demeure")
async def penalites_mise(body: _MiseEnDemeure, user=Depends(auth.require("conformite"))):
    """Enregistre une mise en demeure reçue de la BCEAO ou de la Commission Bancaire (une par référence)."""
    from . import obligations
    qui, ref = _penal_qui(user), _penal_ref(body.reference)
    recue, lim = _penal_jour(body.recue_le, "date de réception"), _penal_jour(body.date_limite, "date limite")
    if recue > obligations.today():
        raise HTTPException(422, "date de réception future")
    if lim < recue:
        raise HTTPException(422, "date limite antérieure à la réception de la mise en demeure")
    if bool(body.obligation) != bool(body.periode):
        raise HTTPException(422, "obligation et période du calendrier : les deux ou aucune")
    f = _penal_filiale(user)
    if body.obligation:
        o = await S["store"].get_object(obligations.KIND, body.obligation)
        if not o:
            raise HTTPException(422, "obligation inconnue du calendrier")
        if not any(x["periode"] == body.periode for x in obligations.periods(o, back=24, cal=await _cal_de(f), filiale=f)):
            raise HTTPException(422, f"période {body.periode} inconnue pour cette obligation (libellé exact du calendrier)")
    import hashlib
    oid = "mise_" + hashlib.sha256(f"{f}|{ref.lower()}".encode()).hexdigest()[:24]
    data = {"id": oid, "reference": ref, "document": body.document.strip(), "recue_le": recue.isoformat(),
            "date_limite": lim.isoformat(), "obligation": body.obligation, "periode": body.periode, "filiale": f,
            "par": user.get("name"), "par_id": qui, "cree_le": datetime.now(timezone.utc).isoformat()}
    if not await S["store"].create_object_if_absent(KIND_MISE, oid, data):
        raise HTTPException(409, "mise en demeure déjà enregistrée sous cette référence")
    await audit.record("penalites.mise_en_demeure", user.get("name"), None, empreinte_reference=audit.fp(ref))
    return {"ok": True, "id": oid}


class _Transmission(BaseModel):
    mise: str = Field(min_length=5, max_length=80)
    le: str
    motif: str | None = Field(default=None, max_length=500)


KIND_PENAL_VERROU = "penalite_attestation"


@app.post("/api/penalites/transmission")
async def penalites_transmission(body: _Transmission, user=Depends(auth.require("conformite"))):
    """Atteste la transmission du document réclamé par une mise en demeure (une seule fois, date non future). Une
    date qui efface un retard déjà couru, ou déclarée plusieurs jours avant l'attestation, exige un motif écrit ;
    une échéance liée déjà remise au calendrier fait foi."""
    from . import obligations
    qui = _penal_qui(user)
    f = _penal_filiale(user)
    m = await S["store"].get_object(KIND_MISE, body.mise)
    if not m or _normaliser_filiale(m.get("filiale")) != f:
        raise HTTPException(404, "mise en demeure inconnue dans votre filiale active")
    if m.get("transmise_le"):
        raise HTTPException(409, "transmission déjà attestée")
    le = _penal_jour(body.le, "date de transmission")
    auj = obligations.today()
    if le > auj or le < date.fromisoformat(m["recue_le"]):
        raise HTTPException(422, "date de transmission : ni future, ni antérieure à la réception de la mise en demeure")
    if m.get("obligation") and m.get("periode"):
        o = await S["store"].get_object(obligations.KIND, m["obligation"])
        if o and obligations._realisations(o, f).get(m["periode"]):
            raise HTTPException(409, "échéance liée déjà remise au calendrier : sa date de remise fait foi")
    lim = date.fromisoformat(m["date_limite"])
    efface = auj > lim and le <= lim
    antidatee = (auj - le).days > obligations.DECLARATION_TARDIVE_JOURS
    if (efface or antidatee) and len((body.motif or "").strip()) < 20:
        raise HTTPException(422, "date qui efface un retard déjà couru ou déclarée plus de "
                                 f"{obligations.DECLARATION_TARDIVE_JOURS} jours avant l'attestation : motif écrit "
                                 "obligatoire (20 caractères au moins, preuve de l'envoi)")
    if not await S["store"].create_object_if_absent(KIND_PENAL_VERROU, f"trans_{body.mise}", {"par_id": qui}):
        raise HTTPException(409, "transmission déjà attestée")
    await S["store"].put_object(KIND_MISE, body.mise, {**m, "transmise_le": le.isoformat(), "transmise_par": qui,
                                                       "transmise_par_nom": user.get("name"),
                                                       "motif_transmission": (body.motif or "").strip()[:500] or None})
    await audit.record("penalites.transmission", user.get("name"), None, mise=body.mise, motif=bool(body.motif))
    return {"ok": True}


class _Notification(BaseModel):
    reference: str
    mois: str = Field(min_length=7, max_length=7)
    montant: int | str
    notifiee_le: str


@app.post("/api/penalites/notification")
async def penalites_notification(body: _Notification, user=Depends(auth.require("conformite"))):
    """Enregistre la notification mensuelle des pénalités calculées par la BCEAO (montant en F CFA entiers)."""
    from . import obligations, penalites as P
    qui, ref = _penal_qui(user), _penal_ref(body.reference)
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", body.mois):
        raise HTTPException(422, "mois : AAAA-MM")
    mt = P.montant_entier(body.montant)
    if mt is None:
        raise HTTPException(422, "montant : F CFA entiers, sans décimale ni séparateur ambigu")
    le = _penal_jour(body.notifiee_le, "date de notification")
    if le > obligations.today() or le.isoformat()[:7] < body.mois:
        raise HTTPException(422, "date de notification : ni future, ni antérieure au mois notifié")
    f = _penal_filiale(user)
    import hashlib
    oid = "notif_" + hashlib.sha256(f"{f}|{body.mois}".encode()).hexdigest()[:24]     # une par filiale et par mois
    data = {"id": oid, "reference": ref, "mois": body.mois, "montant": mt, "notifiee_le": le.isoformat(), "filiale": f,
            "par": user.get("name"), "par_id": qui, "cree_le": datetime.now(timezone.utc).isoformat()}
    if not await S["store"].create_object_if_absent(KIND_NOTIF, oid, data):
        raise HTTPException(409, f"notification du mois {body.mois} déjà enregistrée : une notification rectificative "
                                 "se traite avec la BCEAO, hors de SOVRA")
    await audit.record("penalites.notification", user.get("name"), None, mois=body.mois, montant=mt)
    return {"ok": True, "id": oid}


class _Autorisation(BaseModel):
    notification: str = Field(min_length=5, max_length=80)
    le: str


@app.post("/api/penalites/autorisation")
async def penalites_autorisation(body: _Autorisation, user=Depends(auth.require("conformite", "responsable"))):
    """Atteste l'autorisation de prélèvement émise HORS de SOVRA, par une autre personne que celle qui a enregistré la
    notification (séparation des tâches)."""
    from . import obligations
    qui = _penal_qui(user)
    n = await S["store"].get_object(KIND_NOTIF, body.notification)
    if not n or _normaliser_filiale(n.get("filiale")) != _penal_filiale(user):
        raise HTTPException(404, "notification inconnue dans votre filiale active")
    if n.get("autorisee_le"):
        raise HTTPException(409, "autorisation déjà attestée")
    if n.get("par_id") == qui:
        raise HTTPException(403, "séparation des tâches : l'autorisation s'atteste par une autre personne que celle qui "
                                 "a enregistré la notification")
    le = _penal_jour(body.le, "date d'autorisation")
    if le > obligations.today() or le < date.fromisoformat(n["notifiee_le"]):
        raise HTTPException(422, "date d'autorisation : ni future, ni antérieure à la notification")
    if not await S["store"].create_object_if_absent(KIND_PENAL_VERROU, f"aut_{body.notification}", {"par_id": qui}):
        raise HTTPException(409, "autorisation déjà attestée")
    await S["store"].put_object(KIND_NOTIF, body.notification, {**n, "autorisee_le": le.isoformat(), "autorisee_par": qui,
                                                                "autorisee_par_nom": user.get("name")})
    await audit.record("penalites.autorisation", user.get("name"), None, notification=body.notification)
    return {"ok": True}

# ── Engagements sur parties liées (limite globale, déduction, autorisation, conditions) ─────────────────────────────────────
PARTIES_LIEES_ROLES = ("conformite", "responsable", "analyste-risque", "direction")
_PLI_CACHE, _PLI_VERROU = {}, asyncio.Lock()


async def _parties_liees_calcul(user, force=False):
    import time as _t
    f = groupe.filiale_de(user) if groupe.actif() else None
    async with _PLI_VERROU:
        r = _PLI_CACHE.get(f or "*")
        if not r or (force and _t.time() - r["_t"] > 60) or _t.time() - r["_t"] > _CONTROLE_CACHE_S:
            r = await S["parties_liees"].executer(tools.REGISTRY, f, zone_de=_zone_de)
            r["_t"] = _t.time()
            _PLI_CACHE[f or "*"] = r
    return r


@app.get("/api/parties-liees")
async def parties_liees_etat(force: bool = False, user=Depends(auth.require(*PARTIES_LIEES_ROLES))):
    """Engagements sur parties liées rapportés aux fonds propres, limite globale, déduction (CEMAC), contreparties par
    code interne, autorisations, conditions, historique, écarts et dossiers."""
    r = await _parties_liees_calcul(user, force)
    dossiers, rang = {}, {"en_cours": 0, "termine": 1, "abandonne": 2}
    for d in await S["store"].list_objects_filtre("chaine_dossier", egal={"chaine": "parties_liees"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            ref = (d.get("donnees") or {}).get("reference_anomalie")
            if ref and (ref not in dossiers or rang.get(d["statut"], 3) < rang.get(dossiers[ref]["statut"], 3)):
                dossiers[ref] = {"id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue")}
    # un écart d'ensemble suivi garde son dossier ouvert d'une période à l'autre (clés annuelles ou mensuelles)
    ouverts = {}
    for d in await S["store"].list_objects_filtre("chaine_dossier", ["en_cours", "attente_validation"],
                                                  {"chaine": "parties_liees"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            x = d.get("donnees") or {}
            ouverts[(_normaliser_filiale(d.get("filiale")), x.get("regle"), x.get("objet"))] = {
                "id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue")}
    from .chaines import donnees_parties_liees
    for a in r["anomalies"]:
        if a["cle"] not in dossiers:
            k = (_normaliser_filiale(a.get("filiale")), a["regle"], donnees_parties_liees(a)["objet"])
            if k in ouverts:
                dossiers[a["cle"]] = ouverts[k]
    visibles = [a for a in r["anomalies"] if groupe.dans_filiale_active(user, a.get("filiale"))]
    await audit.record("parties_liees.consultation", user.get("name"), None, anomalies=len(visibles))
    return {"le": r["le"], "date": r["date"], "erreurs": r.get("erreurs") or [], "actif": S["parties_liees"].actif,
            "parametres": {k: S["parties_liees"].p[k] for k in ("marge_points", "tolerance_taux", "exclure_titres_publics", "personnel_conditions_exemptees", "gravite_min")},
            "filiales": [{k: v for k, v in x.items() if k != "anomalies"} for x in r["filiales"]
                         if groupe.dans_filiale_active(user, x.get("filiale"))],
            "anomalies": [a | {"dossier": dossiers.get(a["cle"])} for a in visibles]}


class _OuvrirPartiesLiees(BaseModel):
    cle: str = Field(min_length=5, max_length=200)


@app.post("/api/parties-liees/ouvrir")
async def parties_liees_ouvrir(body: _OuvrirPartiesLiees,
                              user=Depends(auth.require("conformite", "responsable", "analyste-risque"))):
    """Ouverture manuelle du dossier d'un écart CALCULÉ : les données viennent du calcul du serveur."""
    r = await _parties_liees_calcul(user)
    a = next((a for a in r["anomalies"] if a["cle"] == body.cle and groupe.dans_filiale_active(user, a.get("filiale"))),
             None)
    if a is None:
        raise HTTPException(404, "écart introuvable ou déjà résolu : actualisez la page")
    from .chaines import donnees_parties_liees
    donnees = donnees_parties_liees(a)
    for d in await S["store"].list_objects_filtre("chaine_dossier", ["en_cours", "attente_validation"],
                                                  {"chaine": "parties_liees"}):
        x = d.get("donnees") or {}
        if d.get("did") and _normaliser_filiale(d.get("filiale")) == _normaliser_filiale(a.get("filiale")) \
                and x.get("regle") == donnees["regle"] and x.get("objet") == donnees["objet"]:
            raise HTTPException(409, f"déjà suivi par le dossier {d.get('reference')} (en cours)")
    try:
        d = await (await _chaines()).creer("parties_liees", donnees, user, confiance=True)
    except ChaineError as e:
        raise HTTPException(409, str(e))
    return {"id": d["did"], "reference": d["reference"]}


class _SimulerPartiesLiees(BaseModel):
    filiale: str | None = Field(default=None, max_length=80)
    montant: float = Field(gt=0, le=1e15)
    categorie: str = Field(default="actionnaire", max_length=40)
    droits_vote: float | None = Field(default=None, ge=0, le=1)
    contrepartie: str | None = Field(default=None, max_length=80)
    montant_garanti: float | None = Field(default=None, ge=0, le=1e15)
    nature: str = Field(default="credit", max_length=20)


@app.post("/api/parties-liees/simuler")
async def parties_liees_simuler(body: _SimulerPartiesLiees, user=Depends(auth.require(*PARTIES_LIEES_ROLES))):
    """Effet d'un nouvel engagement sur une partie liée sur la limite globale et la déduction. Ne modifie rien."""
    from .parties_liees import simuler
    r = await _parties_liees_calcul(user)
    f = next((x for x in r["filiales"] if groupe.dans_filiale_active(user, x.get("filiale"))
              and (body.filiale is None or _normaliser_filiale(x.get("filiale")) == _normaliser_filiale(body.filiale))),
             None)
    if f is None:
        raise HTTPException(404, "aucun calcul des parties liées pour cette filiale")
    res = simuler(f, S["parties_liees"].regs[f["zone"]], body.montant, body.categorie, body.droits_vote,
                  body.contrepartie, body.montant_garanti, body.nature)
    await audit.record("parties_liees.simulation", user.get("name"), None, depasse=res.get("depasse"))
    return res


# ── Coussins de fonds propres (exigence globale, montant maximal distribuable, distributions) ─────────────────────────────────────
COUSSINS_ROLES = ("conformite", "responsable", "analyste-risque", "direction")
_COU_CACHE, _COU_VERROU = {}, asyncio.Lock()


async def _coussins_calcul(user, force=False):
    import time as _t
    f = groupe.filiale_de(user) if groupe.actif() else None
    async with _COU_VERROU:
        r = _COU_CACHE.get(f or "*")
        if not r or (force and _t.time() - r["_t"] > 60) or _t.time() - r["_t"] > _CONTROLE_CACHE_S:
            r = await S["coussins"].executer(tools.REGISTRY, f, zone_de=_zone_de)
            r["_t"] = _t.time()
            _COU_CACHE[f or "*"] = r
    return r


@app.get("/api/coussins")
async def coussins_etat(force: bool = False, user=Depends(auth.require(*COUSSINS_ROLES))):
    """CET1 disponible pour les coussins, exigence globale (conservation, contracyclique pondéré, systémique),
    quartile et montant maximal distribuable, distributions, hausses annoncées, historique, écarts et dossiers."""
    r = await _coussins_calcul(user, force)
    dossiers, rang = {}, {"en_cours": 0, "termine": 1, "abandonne": 2}
    for d in await S["store"].list_objects_filtre("chaine_dossier", egal={"chaine": "coussins"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            ref = (d.get("donnees") or {}).get("reference_anomalie")
            if ref and (ref not in dossiers or rang.get(d["statut"], 3) < rang.get(dossiers[ref]["statut"], 3)):
                dossiers[ref] = {"id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue")}
    # un écart d'ensemble suivi garde son dossier ouvert d'une période à l'autre (clés annuelles ou mensuelles)
    ouverts = {}
    for d in await S["store"].list_objects_filtre("chaine_dossier", ["en_cours", "attente_validation"],
                                                  {"chaine": "coussins"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            x = d.get("donnees") or {}
            ouverts[(_normaliser_filiale(d.get("filiale")), x.get("regle"), x.get("objet"))] = {
                "id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue")}
    from .chaines import donnees_coussins
    for a in r["anomalies"]:
        if a["cle"] not in dossiers:
            k = (_normaliser_filiale(a.get("filiale")), a["regle"], donnees_coussins(a)["objet"])
            if k in ouverts:
                dossiers[a["cle"]] = ouverts[k]
    visibles = [a for a in r["anomalies"] if groupe.dans_filiale_active(user, a.get("filiale"))]
    await audit.record("coussins.consultation", user.get("name"), None, anomalies=len(visibles))
    return {"le": r["le"], "date": r["date"], "erreurs": r.get("erreurs") or [], "actif": S["coussins"].actif,
            "parametres": {k: S["coussins"].p[k] for k in ("marge_points", "horizon_annonce_jours", "fenetre_distributions_jours", "distributions_deduites", "gravite_min")},
            "filiales": [{k: v for k, v in x.items() if k != "anomalies"} for x in r["filiales"]
                         if groupe.dans_filiale_active(user, x.get("filiale"))],
            "anomalies": [a | {"dossier": dossiers.get(a["cle"])} for a in visibles]}


class _OuvrirCoussins(BaseModel):
    cle: str = Field(min_length=5, max_length=200)


@app.post("/api/coussins/ouvrir")
async def coussins_ouvrir(body: _OuvrirCoussins,
                              user=Depends(auth.require("conformite", "responsable", "analyste-risque"))):
    """Ouverture manuelle du dossier d'un écart CALCULÉ : les données viennent du calcul du serveur."""
    r = await _coussins_calcul(user)
    a = next((a for a in r["anomalies"] if a["cle"] == body.cle and groupe.dans_filiale_active(user, a.get("filiale"))),
             None)
    if a is None:
        raise HTTPException(404, "écart introuvable ou déjà résolu : actualisez la page")
    from .chaines import donnees_coussins
    donnees = donnees_coussins(a)
    for d in await S["store"].list_objects_filtre("chaine_dossier", ["en_cours", "attente_validation"],
                                                  {"chaine": "coussins"}):
        x = d.get("donnees") or {}
        if d.get("did") and _normaliser_filiale(d.get("filiale")) == _normaliser_filiale(a.get("filiale")) \
                and x.get("regle") == donnees["regle"] and x.get("objet") == donnees["objet"]:
            raise HTTPException(409, f"déjà suivi par le dossier {d.get('reference')} (en cours)")
    try:
        d = await (await _chaines()).creer("coussins", donnees, user, confiance=True)
    except ChaineError as e:
        raise HTTPException(409, str(e))
    return {"id": d["did"], "reference": d["reference"]}


class _SimulerCoussins(BaseModel):
    filiale: str | None = Field(default=None, max_length=80)
    dividende: float = Field(default=0.0, ge=0, le=1e15)
    apr_supplementaire: float = Field(default=0.0, ge=0, le=1e16)
    variation_cet1: float = Field(default=0.0, ge=-1e15, le=1e15)
    contracyclique: float | None = Field(default=None, ge=0, le=0.05)


@app.post("/api/coussins/simuler")
async def coussins_simuler(body: _SimulerCoussins, user=Depends(auth.require(*COUSSINS_ROLES))):
    """Effet d'un dividende, d'actifs pondérés supplémentaires, d'une variation du CET1 ou d'un autre taux
    contracyclique sur les coussins et le montant maximal distribuable. Ne modifie rien."""
    from .coussins import simuler
    r = await _coussins_calcul(user)
    f = next((x for x in r["filiales"] if groupe.dans_filiale_active(user, x.get("filiale"))
              and (body.filiale is None or _normaliser_filiale(x.get("filiale")) == _normaliser_filiale(body.filiale))),
             None)
    if f is None:
        raise HTTPException(404, "aucun calcul des coussins pour cette filiale")
    res = simuler(f, f["minima"], tuple(f["grille"]), body.dividende, body.apr_supplementaire, body.variation_cet1,
                  body.contracyclique)
    await audit.record("coussins.simulation", user.get("name"), None, restreint=res.get("restreint"))
    return res


# ── Liquidité intrajournalière (STAR-UEMOA, SYGMA) ─────────────────────────────────────
INTRAJOURNALIER_ROLES = ("conformite", "responsable", "analyste-risque", "direction")
_IJ_CACHE, _IJ_VERROU = {}, asyncio.Lock()


async def _intrajournalier_calcul(user, force=False):
    import time as _t
    f = groupe.filiale_de(user) if groupe.actif() else None
    async with _IJ_VERROU:
        r = _IJ_CACHE.get(f or "*")
        if not r or (force and _t.time() - r["_t"] > 60) or _t.time() - r["_t"] > _CONTROLE_CACHE_S:
            r = await S["intrajournalier"].executer(tools.REGISTRY, f, zone_de=_zone_de)
            r["_t"] = _t.time()
            _IJ_CACHE[f or "*"] = r
    return r


@app.get("/api/intrajournalier")
async def intrajournalier_etat(force: bool = False, user=Depends(auth.require(*INTRAJOURNALIER_ROLES))):
    """Outils de suivi de la liquidité intrajournalière jour par jour (utilisation maximale, liquidité disponible,
    paiements, obligations à heure fixe, solde de fin de journée, scénarios de crise), écarts et dossiers ouverts."""
    r = await _intrajournalier_calcul(user, force)
    dossiers, rang = {}, {"en_cours": 0, "termine": 1, "abandonne": 2}
    for d in await S["store"].list_objects_filtre("chaine_dossier", egal={"chaine": "intrajournalier"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            ref = (d.get("donnees") or {}).get("reference_anomalie")
            if ref and (ref not in dossiers or rang.get(d["statut"], 3) < rang.get(dossiers[ref]["statut"], 3)):
                dossiers[ref] = {"id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue")}
    # un écart d'ensemble suivi garde son dossier ouvert d'une période à l'autre (clés annuelles ou mensuelles)
    ouverts = {}
    for d in await S["store"].list_objects_filtre("chaine_dossier", ["en_cours", "attente_validation"],
                                                  {"chaine": "intrajournalier"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            x = d.get("donnees") or {}
            ouverts[(_normaliser_filiale(d.get("filiale")), x.get("regle"), x.get("objet"))] = {
                "id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue")}
    from .chaines import donnees_intrajournalier
    for a in r["anomalies"]:
        if a["cle"] not in dossiers:
            k = (_normaliser_filiale(a.get("filiale")), a["regle"], donnees_intrajournalier(a)["objet"])
            if k in ouverts:
                dossiers[a["cle"]] = ouverts[k]
    visibles = [a for a in r["anomalies"] if groupe.dans_filiale_active(user, a.get("filiale"))]
    await audit.record("intrajournalier.consultation", user.get("name"), None, anomalies=len(visibles))
    return {"le": r["le"], "date": r["date"], "erreurs": r.get("erreurs") or [], "actif": S["intrajournalier"].actif,
            "parametres": {k: S["intrajournalier"].p[k] for k in ("jours", "part_alerte", "part_contrepartie",
                                                                  "decote_stress", "gravite_min")},
            "filiales": [{k: v for k, v in x.items() if k != "anomalies"} for x in r["filiales"]
                         if groupe.dans_filiale_active(user, x.get("filiale"))],
            "anomalies": [a | {"dossier": dossiers.get(a["cle"])} for a in visibles]}


class _OuvrirIntrajournalier(BaseModel):
    cle: str = Field(min_length=5, max_length=200)


@app.post("/api/intrajournalier/ouvrir")
async def intrajournalier_ouvrir(body: _OuvrirIntrajournalier,
                              user=Depends(auth.require("conformite", "responsable", "analyste-risque"))):
    """Ouverture manuelle du dossier d'un écart CALCULÉ : les données viennent du calcul du serveur."""
    r = await _intrajournalier_calcul(user)
    a = next((a for a in r["anomalies"] if a["cle"] == body.cle and groupe.dans_filiale_active(user, a.get("filiale"))),
             None)
    if a is None:
        raise HTTPException(404, "écart introuvable ou déjà résolu : actualisez la page")
    from .chaines import donnees_intrajournalier
    donnees = donnees_intrajournalier(a)
    for d in await S["store"].list_objects_filtre("chaine_dossier", ["en_cours", "attente_validation"],
                                                  {"chaine": "intrajournalier"}):
        x = d.get("donnees") or {}
        if d.get("did") and _normaliser_filiale(d.get("filiale")) == _normaliser_filiale(a.get("filiale")) \
                and x.get("regle") == donnees["regle"] and x.get("objet") == donnees["objet"]:
            raise HTTPException(409, f"déjà suivi par le dossier {d.get('reference')} (en cours)")
    try:
        d = await (await _chaines()).creer("intrajournalier", donnees, user, confiance=True)
    except ChaineError as e:
        raise HTTPException(409, str(e))
    return {"id": d["did"], "reference": d["reference"]}


class _SimulerIntrajournalier(BaseModel):
    filiale: str | None = Field(default=None, max_length=80)
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    decote: float = Field(default=0.0, ge=0, le=0.9)
    sans_lignes: bool = False
    defaut_premiere_contrepartie: bool = False


@app.post("/api/intrajournalier/simuler")
async def intrajournalier_simuler(body: _SimulerIntrajournalier, user=Depends(auth.require(*INTRAJOURNALIER_ROLES))):
    """Rejoue une journée lue sous un scénario de crise (décote supplémentaire des titres, retrait des lignes, défaut de
    la première contrepartie). Ne modifie rien : aucun paiement n'est émis ni retenu."""
    from datetime import date as _date
    from .intrajournalier import _lire, simuler
    r = await _intrajournalier_calcul(user)
    f = next((x for x in r["filiales"] if groupe.dans_filiale_active(user, x.get("filiale"))
              and (body.filiale is None or _normaliser_filiale(x.get("filiale")) == _normaliser_filiale(body.filiale))),
             None)
    if f is None:
        raise HTTPException(404, "aucun suivi de liquidité intrajournalière pour cette filiale")
    j = next((x for x in f["jours"] if x["date"] == body.date), None)
    if j is None:
        raise HTTPException(404, "journée absente de la période suivie")
    mod = S["intrajournalier"]
    auj = _date.fromisoformat(r["date"])
    par_f, _ = await mod.lire(tools.REGISTRY, f.get("filiale") if groupe.actif() else None, auj)
    b = par_f.get(f.get("filiale")) or {"reglements": [], "disponibles": [], "echecs": set(), "tronque": False}
    if "reglements" in b.get("echecs", set()) or b.get("tronque"):
        raise HTTPException(503, "relecture des règlements incomplète (source en échec ou lecture tronquée) : réessayer")
    jours, dispo, _, _ = _lire(b["reglements"], b["disponibles"], auj, auj - timedelta(days=mod.p["jours"]),
                               mod.regs[f["zone"]].get("decalage_heures", 0))
    d = _date.fromisoformat(body.date)
    if not jours.get(d) and j.get("nombre"):
        raise HTTPException(503, "la journée n'a pas pu être relue à l'identique : réessayer")
    res = simuler(jours.get(d, []), dispo.get(d), mod.regs[f["zone"]], decote=body.decote, sans_lignes=body.sans_lignes,
                  defaut_contrepartie=j["premiere_contrepartie"] if body.defaut_premiere_contrepartie else None)
    await audit.record("intrajournalier.simulation", user.get("name"), None, couvert=res.get("couvert"))
    return {**{k: v for k, v in res.items() if k != "retards"}, "date": body.date,
            "contrepartie_en_defaut": j["premiere_contrepartie"] if body.defaut_premiere_contrepartie else None}


# ── Tests de résistance (scénarios de choc sur les résultats des contrôles prudentiels) ─────────────────────────
RESISTANCE_ROLES = PRUDENTIEL_ROLES


async def _resistance_calcul(user, scenarios=None, force=False):
    from . import resistance
    if not S["resistance_actif"]:
        raise HTTPException(409, "tests de résistance désactivés par la configuration de la banque (resistance.actif)")
    r = await _prudentiel_resultats(force)
    base = resistance.blocs(r["resultats"], _voir(user), _normaliser_filiale)
    for f in _attendues():
        if _voir(user)(f):
            base.setdefault(f, {})
    indispo = sorted(d for d, x in r["resultats"].items() if not isinstance(x, dict))
    return resistance.executer(scenarios or S["resistance_scenarios"], base), indispo


async def _resistance_dossiers(user):
    """Dossier le plus actif par (filiale, scénario) : en cours, sinon terminé, sinon abandonné."""
    out, rang = {}, {"en_cours": 0, "termine": 1, "abandonne": 2}
    for d in await S["store"].list_objects_filtre("chaine_dossier", egal={"chaine": "resistance"}):
        f = _normaliser_filiale(d.get("filiale"))
        ref = (d.get("donnees") or {}).get("reference_anomalie")
        if not d.get("did") or d.get("illisible") or not ref or not groupe.peut_voir(user, f):
            continue
        k = (f, ref)
        if k not in out or rang.get(d["statut"], 3) < rang.get(out[k]["statut"], 3):
            out[k] = {"id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue")}
    return out


@app.get("/api/resistance")
async def resistance_etat(force: bool = False, user=Depends(auth.require(*RESISTANCE_ROLES))):
    """Scénarios de choc appliqués aux derniers résultats de solvabilité, grands risques, liquidité et créances, par
    filiale visible. Ne modifie rien."""
    from . import resistance
    if not S["resistance_actif"]:
        return {"le": datetime.now(timezone.utc).isoformat(timespec="seconds"), "actif": False, "filiales": [],
                "illustratifs": False, "controles_indisponibles": [], "chocs": {}}
    filiales, indispo = await _resistance_calcul(user, force=force)
    dossiers = await _resistance_dossiers(user)
    for fi in filiales:
        for sc in fi["scenarios"]:
            sc["dossier"] = dossiers.get((fi["filiale"], sc["cle"]))
    await audit.record("resistance.consultation", user.get("name"), None, filiales=len(filiales),
                       non_tenus=sum(sc["verdict"] == "ne_resiste_pas" for fi in filiales for sc in fi["scenarios"]))
    return {"le": datetime.now(timezone.utc).isoformat(timespec="seconds"), "actif": True, "filiales": filiales,
            "illustratifs": S["resistance_illustratifs"], "controles_indisponibles": indispo,
            "chocs": {k: {p: {"min": lo, "max": hi, "type": t.__name__} for p, (lo, hi, t) in v.items()}
                      for k, v in resistance.CHOCS.items()}}


class _SimulerResistance(BaseModel):
    libelle: str = Field(default="Scénario simulé", min_length=3, max_length=120)
    chocs: dict


@app.post("/api/resistance/simuler")
async def resistance_simuler(body: _SimulerResistance, user=Depends(auth.require(*RESISTANCE_ROLES))):
    """Scénario libre (mêmes chocs et mêmes bornes que la configuration) : rien n'est enregistré ni ouvert."""
    from . import resistance
    try:
        chocs = resistance.valider_chocs(body.chocs)
    except ValueError as e:
        raise HTTPException(422, str(e))
    filiales, indispo = await _resistance_calcul(user, {"simule": {"libelle": body.libelle, "chocs": chocs}})
    await audit.record("resistance.simulation", user.get("name"), None, chocs=sorted(chocs),
                       non_tenus=sum(sc["verdict"] == "ne_resiste_pas" for fi in filiales for sc in fi["scenarios"]))
    return {"filiales": filiales, "controles_indisponibles": indispo}


class _OuvrirResistance(BaseModel):
    cle: str = Field(min_length=5, max_length=200)
    filiale: str | None = Field(default=None, max_length=80)


@app.post("/api/resistance/ouvrir")
async def resistance_ouvrir(body: _OuvrirResistance, user=Depends(auth.require("conformite", "responsable",
                                                                               "analyste-risque"))):
    """Dossier d'un scénario NON TENU de la configuration : les données viennent du calcul du serveur."""
    filiales, _ = await _resistance_calcul(user)
    trouve = next(((fi, sc) for fi in filiales if fi["filiale"] == _normaliser_filiale(body.filiale)
                   and groupe.dans_filiale_active(user, fi["filiale"])
                   for sc in fi["scenarios"] if sc["cle"] == body.cle and sc["verdict"] == "ne_resiste_pas"), None)
    if trouve is None:
        raise HTTPException(404, "scénario introuvable, tenu, ou hors de votre filiale active : actualisez la page")
    from .chaines import donnees_resistance
    try:
        d = await (await _chaines()).creer("resistance", donnees_resistance(*trouve), user, confiance=True)
    except ChaineError as e:
        raise HTTPException(409, str(e))
    return {"id": d["did"], "reference": d["reference"]}


@app.get("/api/resistance/note")
async def resistance_note(user=Depends(auth.require(*RESISTANCE_ROLES))):
    """Rapport des tests de résistance (Markdown) pour le comité des risques : projet à relire."""
    from . import resistance
    filiales, _ = await _resistance_calcul(user)
    banque = (settings.platform().get("brand") or {}).get("name") or "la banque"
    texte = resistance.note(filiales, banque, S["resistance_illustratifs"])
    await audit.record("resistance.note", user.get("name"), None, filiales=len(filiales))
    return Response(texte, media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="tests-de-resistance.md"'})


COURRIELS_ROLES = ("conseiller", "responsable", "conformite", "direction")
_COURRIELS_AUDIT = {}


def _courriel_visible(user, d):
    """Cloisonnement : filiale, puis service de la catégorie (la conformité et la direction voient tout ; un courriel
    suspect n'est traité que par la conformité)."""
    roles = set(user.get("roles") or [])
    if not groupe.dans_filiale_active(user, d.get("filiale")):
        return False
    return bool(roles & {"conformite", "direction"}) or bool(roles & set((d.get("roles_etapes") or {}).get("traitement")
                                                                          or []))


@app.get("/api/courriels")
async def courriels_tableau(user=Depends(auth.require(*COURRIELS_ROLES))):
    """Courriels reçus (dossiers « courrier ») : tri, signaux, échéances. Le texte n'est pas renvoyé ici."""
    ch = await _chaines()
    maintenant = datetime.now(timezone.utc)
    depuis = maintenant - timedelta(days=7)

    def instant(v):
        try:
            t = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
            return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            return None
    lignes, cats, visibles = [], {}, set()
    for d in await S["store"].list_objects_filtre("chaine_dossier", egal={"chaine": "courrier"}):
        if not d.get("did") or d.get("illisible") or not _courriel_visible(user, d):
            continue
        x, t = d.get("donnees") or {}, (d.get("productions") or {}).get("tri") or {}
        ouvert = d["statut"] in ("en_cours", "attente_validation")
        ech = instant(t.get("echeance"))
        visibles.add(d["reference"])
        lignes.append({"id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue"),
                       "etape": d["etapes"][d["etape"]]["id"] if d.get("etapes") else None,
                       "recu_le": x.get("recu_le") or d.get("cree_le"), "de": x.get("de"), "de_nom": x.get("de_nom"),
                       "objet": x.get("objet"), "categorie": t.get("categorie"), "libelle_categorie": t.get("libelle_categorie"),
                       "priorite": t.get("priorite"), "fraude": bool(t.get("fraude_suspectee")),
                       "signaux": [{k: sg.get(k) for k in ("id", "libelle", "gravite")} for sg in t.get("signaux") or []],
                       "echeance": t.get("echeance"), "en_retard": bool(ouvert and ech and ech < maintenant),
                       "ouvert": ouvert, "fil": x.get("fil"), "pieces_jointes": len(t.get("pieces_jointes") or [])})
    for r in lignes:      # référence d'un fil seulement si ce dossier est lui-même visible
        if r["fil"] not in visibles:
            r["fil"] = None
    lignes.sort(key=lambda r: instant(r["recu_le"]) or maintenant, reverse=True)
    recents = [r for r in lignes if (instant(r["recu_le"]) or maintenant) >= depuis]
    for r in recents:
        k = r["categorie"] or "non_classe"
        cats[k] = {"libelle": r["libelle_categorie"] or k, "nombre": cats.get(k, {}).get("nombre", 0) + 1}
    import time as _t
    sub = user.get("sub") or user.get("name")
    if _t.time() - _COURRIELS_AUDIT.get(sub, 0) > 600:   # la page s'actualise seule : une trace par 10 minutes
        _COURRIELS_AUDIT[sub] = _t.time()
        await audit.record("courriels.consultation", user.get("name"), None, courriels=len(lignes))
    return {"courriels": lignes[:200], "indicateurs": {
        "recus_7j": len(recents), "a_traiter": sum(1 for r in lignes if r["ouvert"]),
        "suspects": sum(1 for r in recents if r["fraude"]), "hors_delai": sum(1 for r in lignes if r["en_retard"])},
        "categories": [{"id": k, **v} for k, v in sorted(cats.items(), key=lambda kv: -kv[1]["nombre"])],
        "ouverture_auto": bool(ch.params["ouverture_auto"].get("courriels_actif")),
        "boites": sum(1 for _ in ch._sources(tools.REGISTRY, "messagerie.courriels"))}


ETATS_ROLES = ("responsable", "conformite", "direction")
_ETATS_CACHE_S = 600
_ETATS_VERROU = asyncio.Lock()     # une lecture de l'outil de reporting à la fois
_ETATS_CACHE = {}


async def _etat_resultat(user, code, periode=None, force=False):
    import time as _t
    E = S["etats"]
    e = E.etat(code)
    if not e:
        raise HTTPException(404, "état absent du jeu de contrôles")
    from .etats import derniere_periode, periode_valide
    periode = periode or derniere_periode(e["periodicite"])
    if not periode_valide(periode, e["periodicite"]):
        raise HTTPException(400, f"période invalide pour un état {e['periodicite']}")
    f = groupe.filiale_de(user) if groupe.actif() else None
    cle = (f or "*", code, periode)
    async with _ETATS_VERROU:
        r = _ETATS_CACHE.get(cle)
        if (force and not E.trop_tot(f"{f or '*'}:{code}")) or not r or _t.time() - r["_t"] > _ETATS_CACHE_S:
            r = await E.controler(tools.REGISTRY, f, code, periode)
            r["_t"] = _t.time()
            if len(_ETATS_CACHE) > 500:      # périodes consultées au fil de l'eau : le cache ne grossit pas sans fin
                _ETATS_CACHE.clear()
            _ETATS_CACHE[cle] = r
    return {k: v for k, v in r.items() if k != "_t"}


async def _dossiers_etats(user):
    rang, out = {"en_cours": 0, "attente_validation": 0, "termine": 1, "abandonne": 2}, {}
    for d in await S["store"].list_objects_filtre("chaine_dossier", egal={"chaine": "revue_etat"}):
        if d.get("did") and not d.get("illisible") and groupe.dans_filiale_active(user, d.get("filiale")):
            x = d.get("donnees") or {}
            k = (x.get("code_etat"), x.get("periode"))
            if k not in out or rang.get(d["statut"], 3) < rang.get(out[k]["statut"], 3):
                out[k] = {"id": d["did"], "reference": d["reference"], "statut": d["statut"], "issue": d.get("issue"),
                          "etape": d["etapes"][d["etape"]]["id"] if d.get("etapes") else None}
    return out


@app.get("/api/etats")
async def etats_tableau(user=Depends(auth.require(*ETATS_ROLES))):
    ch = await _chaines()
    dossiers = await _dossiers_etats(user)
    lignes = []
    for e in S["etats"].etats:
        try:
            r = await _etat_resultat(user, e["code"])
        except Exception as ex:      # un état illisible n'empêche pas d'afficher les autres
            logging.getLogger("sovra").warning("état %s : contrôle impossible : %s", e["code"], ex)
            r = {"code": e["code"], "libelle": e["libelle"], "periodicite": e["periodicite"], "statut": "indisponible",
                 "periode": None, "ecarts": [], "ratios": [], "postes": [], "motif": "contrôle impossible"}
        lignes.append({k: r.get(k) for k in ("code", "libelle", "periodicite", "periode", "statut", "obligation", "le",
                                             "motif", "empreinte")}
                      | {"ecarts": {g: sum(1 for x in r.get("ecarts") or [] if x["gravite"] == g)
                                    for g in ("bloquant", "a_justifier", "information")},
                         "ratios": r.get("ratios") or [], "dossier": dossiers.get((e["code"], r.get("periode")))})
    await audit.record("etats.consultation", user.get("name"), None, etats=len(lignes))
    roles = set(user.get("roles") or [])
    return {"etats": lignes, "illustratif": S["etats"].illustratif, "configure": bool(S["etats"].etats),
            "peut_ouvrir": bool(roles & {"responsable", "conformite"}),
            "ouverture_auto": bool(ch.params["ouverture_auto"].get("etats_actif"))}


@app.get("/api/etats/{code}")
async def etats_detail(code: str, periode: str | None = None, user=Depends(auth.require(*ETATS_ROLES))):
    r = await _etat_resultat(user, code, periode)
    await audit.record("etats.consultation", user.get("name"), None, etat=code, periode=r["periode"])
    return r | {"dossier": (await _dossiers_etats(user)).get((code, r["periode"]))}


@app.post("/api/etats/{code}/executer")
async def etats_executer(code: str, periode: str | None = None, user=Depends(auth.require(*ETATS_ROLES))):
    if user.get("service") or user.get("passerelle"):
        raise HTTPException(403, "un compte technique ne lance pas les contrôles")
    r = await _etat_resultat(user, code, periode, force=True)
    await audit.record("etats.relecture", user.get("name"), None, etat=code, periode=r["periode"], statut=r["statut"])
    return r


@app.get("/api/controle")
async def controle_etat(user=Depends(auth.require(*CONTROLE_ROLES))):
    return await _controle(user)


@app.post("/api/controle/executer")
async def controle_executer(user=Depends(auth.require(*CONTROLE_ROLES))):
    if user.get("service") or user.get("passerelle"):
        raise HTTPException(403, "un compte technique ne lance pas le contrôle")
    return await _controle(user, force=True)


class ChaineTexte(BaseModel):
    texte: str


@app.post("/api/chaines/dossiers/{did}/commentaire")
async def chaines_commentaire(did: str, body: ChaineTexte, user=Depends(auth.require(*CHAINES_ROLES))):
    await _chaine_dossier(did, user)
    return S["chaines"].decorer(await _chaine_action(S["chaines"].commenter(did, body.texte, user)), user)


@app.post("/api/chaines/dossiers/{did}/abandon")
async def chaines_abandon(did: str, body: ChaineTexte, user=Depends(auth.require(*CHAINES_ROLES))):
    await _chaine_dossier(did, user)
    return S["chaines"].decorer(await _chaine_action(S["chaines"].abandonner(did, body.texte, user)), user)


@app.post("/api/chaines/dossiers/{did}/reprise")
async def chaines_reprise(did: str, user=Depends(auth.require(*CHAINES_ROLES))):
    await _chaine_dossier(did, user)
    return S["chaines"].decorer(await _chaine_action(S["chaines"].rejouer(did, user)), user)


# ── Dossiers d'enquête ───────────────────────────────────────────────────────
ENQUETE = ("conformite", "analyste-risque")


async def _case_dans_filiale(cid, user):
    c = await S["store"].get_case(cid)
    if c and not groupe.dans_filiale_active(user, c.get("filiale")):
        raise HTTPException(404, "Dossier introuvable")


def _case_or_404(case):
    if not case:
        raise HTTPException(404, "Dossier introuvable")
    return S["cases"].decorate(case)


@app.get("/api/dossiers")
async def cases_list(statut: str | None = None, moi: bool = False, user=Depends(auth.require(*ENQUETE))):
    rows = await S["store"].list_cases(statut=statut, assigne_a=user.get("name") if moi else None, limit=500,
                                       filiale=groupe.filiale_de(user))
    rows = [S["cases"].decorate(c) for c in rows]
    order = {"critique": 0, "élevée": 1, "normale": 2}
    rows.sort(key=lambda c: (c["statut"] == "clos", not c["en_retard"], order.get(c["priorite"], 3), str(c.get("echeance"))))
    return {"dossiers": rows, "qualifications": QUALIFICATIONS}


@app.get("/api/dossiers/indicateurs")
async def cases_kpis(user=Depends(auth.require(*ENQUETE))):
    return await S["cases"].indicators(groupe.filiale_de(user))


@app.get("/api/dossiers/{cid}")
async def case_get(cid: str, user=Depends(auth.require(*ENQUETE))):
    await _case_dans_filiale(cid, user)
    case = _case_or_404(await S["store"].get_case(cid))
    mission = await S["store"].get_object("mission", case["mission_id"]) if case.get("mission_id") else None
    return {"dossier": case, "alertes": await S["store"].alerts_for_case(cid),
            "evenements": await S["store"].list_case_events(cid),
            "mission": {k: mission.get(k) for k in ("id", "statut", "etape_courante", "nom")} | {"etapes": len(mission["etapes"])}
            if mission else None, "qualifications": QUALIFICATIONS,
            "validation_requise": {q: S["cases"].needs_validation(case, q) for q in QUALIFICATIONS}}


class CaseNote(BaseModel):
    texte: str


class CaseAssign(BaseModel):
    utilisateur: str | None = None


class CaseClose(BaseModel):
    qualification: str
    motif: str


async def _case_action(coro):
    try:
        return await coro
    except CaseError as e:
        raise HTTPException(422 if "introuvable" not in str(e) else 404, str(e))


@app.post("/api/dossiers/{cid}/commentaire")
async def case_comment(cid: str, body: CaseNote, user=Depends(auth.require(*ENQUETE))):
    await _case_dans_filiale(cid, user)
    return await _case_action(S["cases"].comment(cid, body.texte, user.get("name")))


@app.post("/api/dossiers/{cid}/affectation")
async def case_assign(cid: str, body: CaseAssign, user=Depends(auth.require(*ENQUETE))):
    await _case_dans_filiale(cid, user)
    return S["cases"].decorate(await _case_action(S["cases"].assign(cid, body.utilisateur or user.get("name"), user.get("name"))))


@app.post("/api/dossiers/{cid}/cloture")
async def case_close(cid: str, body: CaseClose, user=Depends(auth.require(*ENQUETE))):
    await _case_dans_filiale(cid, user)
    case, approval = await _case_action(S["cases"].request_closure(cid, body.qualification, body.motif, user))
    return {"dossier": S["cases"].decorate(case), "demande": approval}


@app.post("/api/dossiers/{cid}/investigation")
async def case_investigate(cid: str, user=Depends(auth.require(*ENQUETE))):
    await _case_dans_filiale(cid, user)
    case = _case_or_404(await S["store"].get_case(cid))
    if case["statut"] == "clos":
        raise HTTPException(422, "Dossier clos")
    alerts = await S["store"].alerts_for_case(cid)
    resume = " ; ".join(f"{a['reference']} : {', '.join(a['motifs'])} (montant "
                        f"{((a.get('details') or {}).get('operation') or {}).get('montant')} "
                        f"{((a.get('details') or {}).get('operation') or {}).get('devise', '')})" for a in alerts[-5:])
    try:
        m = await S["missions"].launch("investigation-lcbft", {"client_id": case["entite"], "alerte": resume[:1000]},
                                       user, dossier_id=cid)
    except PermissionError as e:
        raise HTTPException(403, str(e))
    await S["cases"].link_mission(cid, m, user.get("name"))
    return m


@app.get("/api/dossiers/{cid}/rapport")
async def case_report(cid: str, user=Depends(auth.require(*ENQUETE))):
    await _case_dans_filiale(cid, user)
    return {"rapport": await _case_action(S["cases"].report(cid))}


# ── Conformité : registre IA et journal d'audit ──────────────────────────────
async def _systems():
    runs = [r for r in await S["store"].list_eval_runs(5) if r.get("statut") == "termine"]
    last = {"score": runs[0]["score"], "date": runs[0]["created_at"]} if runs else None
    return compliance.registry(last, await agents.custom_assistants(S["store"]))


@app.get("/api/conformite/registre")
async def registre(user=Depends(auth.current_user)):
    return {"systemes": await _systems(), "referentiel": "Règlement (UE) 2024/1689 sur l'IA (indicatif)",
            "avertissement": "Qualification indicative, à valider par la fonction conformité de l'établissement."}


async def _doc_context(s):
    ctx = {"genere_le": audit.now(), "banque": settings.ORG,
           "integrite": audit.JOURNAL.last_report or await audit.JOURNAL.verify(),
           "matrice": S["decisions"].m if "proposer_action" in s.get("outils", []) or s["id"].startswith("augur-") else None}
    if s["id"].startswith("augur-"):
        kind = s["id"].split("-", 1)[1]
        ctx["modele"], ctx["derive"] = scoring.REGISTRY.models[kind].spec, scoring.REGISTRY.drift(kind)
        if ctx["matrice"]:
            ctx["matrice"] = {**ctx["matrice"], "regles": {"promotion_modele": ctx["matrice"]["regles"]["promotion_modele"]}}
        changes = []
        for e in await S["store"].list_audit(type_="decision.finale", limit=5000):
            a = await S["store"].get_approval(e["objet"])
            if a and a["kind"] == "promotion_modele" and (a.get("payload") or {}).get("type") == kind:
                changes.append(e)
        ctx["changements"] = changes
    else:
        aid = s["id"].split("-", 1)[1]
        o = await S["store"].get_object("assistant", aid)
        if o:
            v = S["studio"].view(o)
            if v.get("publiee"):
                v["essai_publie"] = next((e for e in (studio_mod.migrate(o).get("essais") or [])
                                          if e["id"] == v["publiee"].get("essai_id")), None)
                ctx["studio"] = v
            ctx["changements"] = await S["store"].list_audit(objet=aid, limit=5000)
    return ctx


@app.get("/api/conformite/documentation")
async def documentation_all(user=Depends(auth.require("conformite", "sovra-admin"))):
    systems = await _systems()
    parts = [compliance.documentation(s, await _doc_context(s)) for s in systems]
    await audit.record("conformite.documentation", user.get("name"), "tous", systemes=len(systems))
    return {"markdown": "\n\n---\n\n".join(parts), "systemes": len(systems)}


@app.get("/api/conformite/documentation/{sid}")
async def documentation_one(sid: str, user=Depends(auth.require("conformite", "sovra-admin"))):
    s = next((x for x in await _systems() if x["id"] == sid), None)
    if not s:
        raise HTTPException(404, "Système inconnu")
    await audit.record("conformite.documentation", user.get("name"), sid)
    return {"markdown": compliance.documentation(s, await _doc_context(s)), "systeme": sid}


@app.get("/api/conformite/journal/{kind}")
async def journal(kind: str, depuis: str | None = None, jusqua: str | None = None,
                  user=Depends(auth.require("conformite", "sovra-admin"))):
    if kind not in compliance.EXPORTS:
        raise HTTPException(404, "Journal inconnu")
    try:   # dates ISO strictes : elles entrent dans le nom du fichier (en-tête Content-Disposition)
        d1 = date.fromisoformat(depuis).isoformat() if depuis else (date.today() - timedelta(days=30)).isoformat()
        d2 = date.fromisoformat(jusqua).isoformat() if jusqua else date.today().isoformat()
    except ValueError:
        raise HTTPException(422, "Dates attendues au format AAAA-MM-JJ")
    rows = await S["store"].audit_rows(kind, d1, d2, filiale=groupe.filiale_de(user))  # cloisonnement
    await audit.record("audit.export", user.get("name"), kind, depuis=d1, jusqua=d2, lignes=len(rows))
    return Response(compliance.to_csv(kind, rows), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="sovra-{kind}-{d1}-{d2}.csv"'})


# ── Journal d'audit infalsifiable ─────────────────────────────────────────────
AUDITEURS = ("conformite", "sovra-admin")


@app.get("/api/audit/integrite")
async def audit_integrity(user=Depends(auth.require(*AUDITEURS))):
    return audit.JOURNAL.last_report or await audit.JOURNAL.verify()


@app.post("/api/audit/verification")
async def audit_verify(user=Depends(auth.require(*AUDITEURS))):
    r = await audit.JOURNAL.verify()
    await audit.record("audit.verification", user.get("name"), None, integre=r["integre"], entrees=r["entrees"],
                       anomalies=len(r["anomalies"]))
    return r


@app.post("/api/audit/sceau")
async def audit_seal(user=Depends(auth.require(*AUDITEURS))):
    return {"sceau": await audit.JOURNAL.seal()}


@app.get("/api/audit/cles")
async def audit_keys(user=Depends(auth.current_user)):
    """Clés publiques de scellement : à remettre aux auditeurs pour une vérification indépendante."""
    j = audit.JOURNAL
    return {"cle_courante": {"id": j.signer.id, "publique": j.signer.public, "ephemere": j.signer.ephemere},
            "cles_de_confiance": [{"id": k, "publique": v} for k, v in j.trusted.items()]}


@app.get("/api/audit/export")
async def audit_export(user=Depends(auth.require(*AUDITEURS))):
    """Export intégral (JSON Lines) pour une vérification INDÉPENDANTE (tools/verifier_audit.py)."""
    if groupe.actif() and set(groupe.filiales()) - set(groupe.perimetre(user)):
        raise HTTPException(403, "Journal intégral : réservé aux fonctions du groupe ; utilisez l'export par filiale "
                                 "ou par régulateur (/api/groupe/audit)")
    await audit.record("audit.export", user.get("name"), "journal_integral")

    async def lines():
        after = 0
        while True:
            page = await S["store"].list_audit(after_seq=after, limit=5000)
            if not page:
                break
            for e in page:
                yield json.dumps({k: e[k] for k in ("seq", "ts", "type", "acteur", "objet", "canon", "hash")},
                                 ensure_ascii=False) + "\n"
            after = page[-1]["seq"]
    return StreamingResponse(lines(), media_type="application/x-ndjson",
                             headers={"Content-Disposition": 'attachment; filename="sovra-journal-audit.jsonl"'})


# ── Groupe multi-filiales ────────────────────────────────────────────────────
@app.get("/api/groupe")
async def groupe_view(user=Depends(auth.current_user)):
    from . import coffre
    return {**groupe.decrire(), "perimetre": groupe.perimetre(user), "filiale": groupe.filiale_de(user),
            "coffre": coffre.COFFRE.etat() if groupe.actif() else None,
            "index_protege": S["codex"].index.etat() if groupe.actif() and S.get("codex") and hasattr(S["codex"].index, "etat") else None,
            "index_bits": settings.INDEX_BITS}


async def _synthese_locale(fils):
    """Volumes par filiale servie par CETTE instance (jamais de contenu)."""
    compte = await S["store"].compte_par_filiale(groupe.siege())
    docs = await S["store"].list_documents()
    out = []
    for f in fils:
        niv = lambda d, f=f: groupe.niveau_de(d["espace"])  # noqa: E731
        prof = await S["profil"].get(f)
        out.append({"id": f, **{k: v for k, v in groupe.filiales()[f].items() if k in ("nom", "pays", "zone", "regulateur", "devise")},
                    **{k: compte.get(f, {}).get(k, 0) for k in ("decisions_en_attente", "alertes_ouvertes",
                                                                 "dossiers_ouverts", "interactions")},
                    "documents": sum(1 for d in docs if d.get("status") == "pret" and (
                        niv(d)[:2] == ("filiale", f) or (niv(d)[0] is None and f == groupe.siege()))),
                    "connecteurs": sum(1 for c in (tools.REGISTRY.connectors.values() if tools.REGISTRY else [])
                                       if tools.REGISTRY.filiale_de(c) == f),
                    "profil_version": prof.get("version", 0),
                    "devise_matrice": S["decisions"].matrice(f)["devise"], "instance": "locale"})
    communs = {"regulateur": {z: sum(1 for d in docs if d.get("status") == "pret" and groupe.niveau_de(d["espace"])[:2] == ("regulateur", z))
                              for z in groupe.zones()},
               "groupe": sum(1 for d in docs if d.get("status") == "pret" and groupe.niveau_de(d["espace"])[0] == "groupe")}
    return out, communs


@app.get("/api/groupe/diagnostic")
async def groupe_diagnostic(user=Depends(auth.current_user)):
    """Recette de l'annuaire : groupes reçus dans le jeton, règle appliquée à chacun, périmètre obtenu, alertes."""
    if not groupe.actif():
        raise HTTPException(404, "Groupe multi-filiales non activé")
    return groupe.diagnostiquer(user)


@app.get("/api/groupe/synthese")
async def groupe_synthese(user=Depends(auth.require("sovra-admin", "conformite", "direction"))):
    """Vue CONSOLIDÉE du groupe sur le périmètre de l'utilisateur : volumes par filiale, jamais de donnée de client.
    Ce qu'une filiale détient (documents, connecteurs, profil) se compte ; son contenu ne se lit que DANS la filiale.
    Filiales servies par une instance NATIONALE : volumes remis et signés par cette instance (fédération)."""
    if not groupe.actif():
        raise HTTPException(404, "Groupe multi-filiales non activé (groupe.actif dans sovra.yaml)")
    per = groupe.perimetre(user, avec_distantes=True)
    out, communs = await _synthese_locale([f for f in per if not groupe.distante(f)])
    for f in [f for f in per if groupe.distante(f)]:
        base = {"id": f, **{k: v for k, v in groupe.filiales()[f].items() if k in ("nom", "pays", "zone", "regulateur", "devise")}}
        try:
            d = await federation.CLIENT.synthese(f, S["store"])
            out.append({**base, **(d or {}), "instance": "nationale"} if d else {**base, "instance": "nationale",
                                                                                  "erreur": "filiale absente de la réponse"})
        except Exception as e:
            out.append({**base, "instance": "nationale", "erreur": str(e)[:160]})
    out.sort(key=lambda x: (x["id"] != groupe.siege(), x["id"]))
    await audit.record("groupe.synthese", user.get("name"), None, perimetre=per)
    return {"groupe": groupe.decrire(), "filiales": out, "documents_communs": communs}


@app.get("/api/groupe/federation/file")
async def groupe_federation_file(user=Depends(auth.require("sovra-admin", "conformite"))):
    """Diffusions en attente (instance nationale injoignable) ; ?reprendre=1 : nouvel essai immédiat."""
    return {"en_attente": await S["store"].list_objects("federation_file", 500)}


@app.post("/api/groupe/federation/reprendre")
async def groupe_federation_reprendre(user=Depends(auth.require("sovra-admin", "conformite"))):
    faits = await federation.CLIENT.reprendre_file(S["store"], S["codex"])
    return {"remises": faits, "en_attente": len(await S["store"].list_objects("federation_file", 500))}


@app.post("/api/groupe/federation/recette")
async def groupe_recette_reseau(echanges: int = 20, user=Depends(auth.require("sovra-admin"))):
    """Campagne de recette du réseau entre pays (procès-verbal daté, journalisé)."""
    if not groupe.actif():
        raise HTTPException(404, "Groupe non activé")
    res = {f: await federation.CLIENT.recette(f, max(1, min(echanges, 200))) for f in groupe.filiales()
           if groupe.distante(f) and groupe.config()["filiales"][f].get("instance")}
    pv = {"date": datetime.now(timezone.utc).isoformat(timespec="seconds"), "par": user.get("name"), "instances": res,
          "conforme": all(r.get("conforme") for r in res.values()) if res else None}
    await S["store"].put_object("federation_recette", pv["date"], pv)
    await audit.record("federation.recette", user.get("name"), None, conforme=pv["conforme"],
                       instances={f: r.get("diagnostic") for f, r in res.items()})
    return pv


@app.get("/api/groupe/federation/sonde")
async def groupe_sonde(user=Depends(auth.require("sovra-admin"))):
    """Recette du réseau entre pays : TLS, certificat, signature, latence et horloge de chaque instance nationale."""
    if not groupe.actif():
        raise HTTPException(404, "Groupe multi-filiales non activé")
    res = {f: await federation.CLIENT.sonde(f) for f in groupe.filiales() if groupe.distante(f)
           and groupe.instance_locale() is None}
    await audit.record("federation.sonde", user.get("name"), None, resultats={f: r.get("signature") for f, r in res.items()})
    return {"instances": res}


@app.post("/api/groupe/diffuser/{doc_id}")
async def groupe_diffuser(doc_id: str, user=Depends(auth.require("sovra-admin", "conformite"))):
    """Remet un document COMMUN (groupe ou régulateur) aux instances nationales concernées."""
    d = await S["codex"]._doc(doc_id)
    if not d or d.get("status") != "pret" or d["espace"] not in tools.espaces_for(user["roles"], user):
        raise HTTPException(404, "Document introuvable")
    niveau, prop, _ = groupe.niveau_de(d["espace"])
    if niveau not in ("groupe", "regulateur"):
        raise HTTPException(422, "Seuls les documents du groupe ou d'un régulateur se diffusent : les documents d'une "
                                 "filiale restent dans son instance")
    groupe.espace_ecriture(user, d["espace"])  # droit de publier à ce niveau (périmètre complet)
    cibles = [f for f in groupe.filiales() if groupe.distante(f) and (niveau == "groupe" or groupe.zone(f) == prop)]
    raw = await S["codex"].originals.get(d["sha256"], None) if d.get("sha256") else None
    if raw is None:
        raise HTTPException(409, "Fichier d'origine indisponible : reversez-le avant de diffuser")
    res = {}
    for f in cibles:
        try:
            res[f] = await federation.CLIENT.diffuser_ou_mettre_en_file(S["store"], f, d, raw, user.get("name"))
        except Exception as e:
            res[f] = {"erreur": str(e)[:160]}
    return {"document": doc_id, "instances": res}


# ── Points d'entrée d'une instance NATIONALE (appelés par l'instance centrale, signés) ──
@app.get("/api/federation/synthese")
async def federation_synthese(request: Request):
    loc, k = federation.appel_entrant(b"", request.headers.get("X-Sovra-Federation"))
    out, _ = await _synthese_locale([loc])
    corps = federation.canon({"filiales": out, "instance": loc, "heure": federation.maintenant()})
    await audit.record("federation.synthese_remise", "instance centrale", loc)
    return Response(corps, media_type="application/json", headers={"X-Sovra-Federation": federation.signer(k, corps)})


@app.post("/api/federation/echo")
async def federation_echo(request: Request):
    """Recette du lien : renvoie la taille et l'empreinte de ce qui a été reçu (signé). 2 Mo au plus."""
    brut = await request.body()
    if len(brut) > 2_000_000:
        raise HTTPException(413, "Écho limité à 2 Mo")
    loc, k = federation.appel_entrant(brut, request.headers.get("X-Sovra-Federation"))
    d = (json.loads(brut).get("donnees") or "").encode()
    corps = federation.canon({"octets": len(d), "empreinte": hashlib.sha256(d).hexdigest(), "heure": federation.maintenant()})
    return Response(corps, media_type="application/json", headers={"X-Sovra-Federation": federation.signer(k, corps)})


@app.post("/api/federation/documents")
async def federation_documents(request: Request):
    brut = await request.body()
    loc, k = federation.appel_entrant(brut, request.headers.get("X-Sovra-Federation"))
    b = json.loads(brut)
    if not federation.niveau_diffusable(b.get("espace", "")):
        raise HTTPException(403, "Niveau refusé : une instance nationale n'accepte que les documents du groupe et de "
                                 "son régulateur")
    raw = base64.b64decode(b["contenu"])
    if hashlib.sha256(raw).hexdigest() != b.get("empreinte"):
        raise HTTPException(422, "Empreinte du document incohérente")
    jid = new_id("job_")
    await S["store"].create_job({"id": jid, "filename": b["nom"], "collection": "connaissance", "espace": b["espace"],
                                 "status": "en_file", "progress": 0, "message": "Diffusé par le groupe",
                                 "created_by": "federation"})
    await S["codex"].ingest(jid, b["nom"], raw, b.get("mime") or "", "connaissance", b["espace"], b["titre"], "federation")
    job = next((j for j in await S["store"].list_jobs(200) if j["id"] == jid), {})
    if job.get("status") == "erreur" and "identique" in (job.get("message") or ""):
        job["status"] = "deja_present"  # remise rejouée après une coupure : idempotente
    await audit.record("federation.document_recu", b.get("publie_par"), b.get("source_id"), espace=b["espace"],
                       empreinte=b["empreinte"])
    corps = federation.canon({"ok": True, "job": jid, "statut": job.get("status")})
    return Response(corps, media_type="application/json", headers={"X-Sovra-Federation": federation.signer(k, corps)})


@app.get("/api/groupe/audit")
async def groupe_audit(filiale: str | None = None, regulateur: str | None = None,
                       user=Depends(auth.require(*AUDITEURS))):
    """Extrait du journal d'audit pour UNE filiale ou pour les filiales d'UN régulateur (inspection). Chaque ligne
    garde son empreinte et son chaînage (prec) : le régulateur vérifie chaque entrée ; l'exhaustivité de l'extrait se
    prouve par l'export intégral, détenu par le groupe."""
    if not groupe.actif():
        raise HTTPException(404, "Groupe multi-filiales non activé")
    if bool(filiale) == bool(regulateur):
        raise HTTPException(422, "Indiquez une filiale OU un régulateur")
    cible = [filiale] if filiale else [f for f, v in groupe.filiales().items() if v.get("zone") == regulateur]
    if not cible or set(cible) - set(groupe.perimetre(user)):
        raise HTTPException(403, "Extrait hors de votre périmètre")
    await audit.record("audit.export_extrait", user.get("name"), filiale or regulateur, filiales=cible)
    siege = groupe.siege()

    # sceau à l'instant de l'export : l'extrait est prouvé complet jusqu'à sa DERNIÈRE entrée, pas seulement
    # jusqu'au dernier scellement périodique
    await audit.JOURNAL.seal_filiales()
    sceaux = [sc for f in cible for sc in await S["store"].list_seals_filiales(f)]
    signer = audit.JOURNAL.signer

    async def lines():
        # 1re ligne : sceaux signés de la tête de chaque sous-chaîne → l'inspecteur prouve que l'extrait est COMPLET
        # jusqu'au dernier sceau (tools/verifier_audit.py --extrait), avec la clé publique reçue par un autre canal
        yield json.dumps({"extrait": {"filiales": cible, "genere_le": audit.now(), "sceaux": sceaux,
                                      "cle_publique_indicative": signer.public if signer else None}},
                         ensure_ascii=False) + "\n"
        limite = {}
        for sc in sceaux:
            limite[sc["filiale"]] = max(limite.get(sc["filiale"], 0), sc["fil_seq"])
        after, hors_chaine, n, apres = 0, 0, 0, 0
        while True:
            page = await S["store"].list_audit(after_seq=after, limit=5000)
            if not page:
                break
            for e in page:
                p = json.loads(e["canon"])
                if ((p.get("contenu") or {}).get("filiale") or siege) not in cible:
                    continue
                if not p.get("filiale_seq"):
                    hors_chaine += 1  # entrée d'avant l'activation du groupe : couverte par le journal intégral
                    continue
                f_e = (p.get("contenu") or {}).get("filiale") or siege
                if p["filiale_seq"] > limite.get(f_e, 0):
                    apres += 1  # écrite pendant l'export : elle figurera, scellée, dans le prochain extrait
                    continue
                n += 1
                yield json.dumps({k: e[k] for k in ("seq", "ts", "type", "acteur", "objet", "canon", "hash")},
                                 ensure_ascii=False) + "\n"
            after = page[-1]["seq"]
        yield json.dumps({"fin_extrait": {"entrees": n, "anterieures_au_groupe": hors_chaine,
                                          "ecrites_pendant_l_export": apres}}) + "\n"
    nom = f"sovra-audit-{filiale or regulateur}.jsonl"
    return StreamingResponse(lines(), media_type="application/x-ndjson",
                             headers={"Content-Disposition": f'attachment; filename="{nom}"'})


@app.get("/api/audit/sceaux")
async def audit_seals_export(user=Depends(auth.require(*AUDITEURS))):
    body = "".join(json.dumps(s, ensure_ascii=False) + "\n" for s in await S["store"].list_seals())
    return Response(body, media_type="application/x-ndjson",
                    headers={"Content-Disposition": 'attachment; filename="sovra-sceaux.jsonl"'})


@app.get("/api/audit/journal")
async def audit_entries(objet: str | None = None, type: str | None = None, apres: int = 0, limite: int = 200,
                        user=Depends(auth.require(*AUDITEURS))):
    if objet or type:
        rows = await S["store"].list_audit(after_seq=apres, limit=min(limite, 1000), objet=objet, type_=type)
    else:  # dernières entrées
        head = await S["store"].audit_head()
        start = max(0, (head["seq"] if head else 0) - min(limite, 1000))
        rows = await S["store"].list_audit(after_seq=max(apres, start), limit=min(limite, 1000))
    out = []
    for r in rows:
        p = json.loads(r["canon"])
        # cloisonnement : une entrée d'une autre filiale n'est pas montrée (la vérification de chaîne, elle, porte
        # sur tout le journal et ne renvoie que des numéros et des empreintes)
        if not groupe.dans_filiale_active(user, (p.get("contenu") or {}).get("filiale")):
            continue
        out.append({"seq": r["seq"], "ts": r["ts"], "type": r["type"], "acteur": r["acteur"], "objet": r["objet"],
                    "contenu": p.get("contenu"), "hash": r["hash"], "prec": p.get("prec")})
    return {"entrees": list(reversed(out))}


# ── Qualité des assistants ───────────────────────────────────────────────────
@app.get("/api/qualite")
async def qualite(user=Depends(auth.current_user)):
    cases, path = quality.load_suite()
    usage = await S["store"].usage(14)
    runs = await S["store"].list_eval_runs()
    if not {"sovra-admin", "conformite"} & set(user["roles"]):
        # les évaluations s'exécutent avec tous les rôles : leurs réponses (documents RH, conformité, données)
        # ne sont montrées qu'à l'administration et à la conformité ; les autres voient les scores
        runs = [{**r, "resultats": [{k: v for k, v in (x or {}).items() if k not in ("texte", "extrait", "reponse")}
                                    for x in (r.get("resultats") or [])]} for r in runs]
    return {"runs": runs, "verification_14j": usage["verification"],
            "satisfaction": usage["satisfaction"], "jeu": {"fichier": path, "cas": len(cases)}}


@app.post("/api/qualite/verificateur/mesure")
async def verifier_measure(user=Depends(auth.require("sovra-admin", "conformite"))):
    """Ce que vaut le contrôle automatique : règles (réglage, contrôle) et, hors démonstration, avis du modèle."""
    reg, ctl = quality.corpus("verification"), quality.corpus("verification_controle")
    r = {"regles": {"reglage": quality.measure_verifier(reg), "controle": quality.measure_verifier(ctl)},
         "modele": None if settings.DEMO or settings.VERIFY_JUDGE == "aucun" else await quality.measure_judge(S["llm"], ctl),
         "le": audit.now(), "par": user.get("name")}
    await S["store"].put_object("verificateur_mesure", "dernier", r)
    await audit.record("qualite.verificateur_mesure", user.get("name"), None,
                       exactitude_regles=r["regles"]["controle"]["exactitude"],
                       exactitude_modele=(r["modele"] or {}).get("exactitude"))
    return r


@app.get("/api/qualite/verificateur/mesure")
async def verifier_measure_last(user=Depends(auth.require("sovra-admin", "conformite"))):
    return await S["store"].get_object("verificateur_mesure", "dernier") or {}


@app.post("/api/qualite/evaluer")
async def evaluer(bg: BackgroundTasks, body: dict | None = None, user=Depends(auth.require("sovra-admin"))):
    """Joue le jeu d'évaluation sur le modèle en service, ou sur un modèle CANDIDAT déclaré dans
    sobriete.candidats (comparaison sur les questions de la banque avant de changer de modèle)."""
    modele = None
    if (body or {}).get("modele"):
        cands = {c["alias"]: c for c in (settings.platform().get("sobriete_config") or {}).get("candidats") or []}
        if body["modele"] not in cands:
            raise HTTPException(400, "Modèle candidat inconnu : déclarez-le dans sobriete.candidats puis « sovra apply ».")
        modele = cands[body["modele"]]
    rid = new_id("eval_")
    await S["store"].create_eval_run({"id": rid, "statut": "en_cours", "progression": 0, "total": 0})
    bg.add_task(quality.run_suite, S["runner"], S["store"], rid, {**user, "roles": auth.ALL_ROLES}, modele)
    await audit.record("qualite.evaluation", user.get("name"), rid, modele=(modele or {}).get("nom") or "en service")
    return {"id": rid}


# ── NEXUS : connecteurs aux systèmes de la banque ────────────────────────────
RESSOURCES = {
    "core_banking": "Core banking", "monetique": "Monétique", "interbancaire": "Interbancaire & SWIFT",
    "mobile_money": "Mobile money", "lcbft": "LCB-FT & sanctions", "bureau_credit": "Bureaux de crédit",
    "reporting": "Reporting réglementaire", "ged": "GED & documents", "crm": "CRM & réclamations",
}


def _cid_dans_filiale(cid, user):
    """Groupe multi-filiales : un connecteur ne s'administre que depuis SA filiale (404 sinon : il n'existe pas
    pour les autres)."""
    c = tools.REGISTRY.connectors.get(cid) if tools.REGISTRY else None
    if groupe.actif() and c is not None and tools.REGISTRY.filiale_de(c) != groupe.filiale_de(user):
        raise HTTPException(404, "Connecteur inconnu")


@app.get("/api/connectors")
async def connectors(user=Depends(auth.current_user)):
    stats = await S["store"].connector_stats()
    items = [{**c.describe(), "stats": stats.get(cid, {})} for cid, c in tools.REGISTRY.connectors.items()
             if not groupe.actif() or tools.REGISTRY.filiale_de(c) == groupe.filiale_de(user)]
    return {"connecteurs": items, "ressources": RESSOURCES,
            "capacites": {k: {"entite": v[0], "description": v[1]} for k, v in CAPABILITIES.items()},
            "disponibles": sorted(tools.REGISTRY.capabilities(user["roles"], groupe.filiale_de(user)))}


@app.post("/api/connectors/{cid}/test")
async def connector_test(cid: str, user=Depends(auth.require("sovra-admin"))):
    _cid_dans_filiale(cid, user)
    c = tools.REGISTRY.connectors.get(cid)
    if not c:
        raise HTTPException(404, "Connecteur inconnu")
    return await c.test()


@app.post("/api/connectors/{cid}/operations/{op}")
async def connector_run(cid: str, op: str, params: dict, user=Depends(auth.current_user)):
    _cid_dans_filiale(cid, user)
    t0 = time.perf_counter()
    try:
        rows = await tools.REGISTRY.call(cid, op, params, user)
    except ConnectorError as e:
        raise HTTPException(422, str(e))
    return {"resultats": rows[:200], "total": len(rows), "duree_ms": int((time.perf_counter() - t0) * 1000)}


class DiagReq(BaseModel):
    operation: str
    parametres: dict = Field(default_factory=dict)


@app.post("/api/connectors/{cid}/diagnostic")
async def connector_diagnostic(cid: str, body: DiagReq, user=Depends(auth.require("sovra-admin"))):
    """Contrôle d'une correspondance sur des données réelles : champs vides, non numériques, dates illisibles."""
    _cid_dans_filiale(cid, user)
    try:
        return await tools.REGISTRY.diagnostic(cid, body.operation, body.parametres, user)
    except ConnectorError as e:
        raise HTTPException(422, str(e))


# ── NEXUS : reconnaissance, recette, mise en service à quatre yeux, rapprochement ──
class LearnReq(BaseModel):
    operation: str
    mode: str = ""
    parametres: dict = Field(default_factory=dict)
    essai_externe: bool = False


class DraftReq(BaseModel):
    mode: str
    modes: dict = Field(default_factory=dict)
    operations_exclues: list = Field(default_factory=list)
    essai: dict = Field(default_factory=dict)
    substitutions: dict = Field(default_factory=dict)
    controles: list = Field(default_factory=list)
    derogation_controles: dict | None = None
    origine: str = ""


class RecetteReq(BaseModel):
    essai_externe: bool = False


class ActivationReq(BaseModel):
    recette_id: str
    motif: str = ""


def _nexus(fn):
    async def run(*a, **k):
        try:
            return await fn(*a, **k)
        except ConnectorError as e:
            # « n'existe pas » (404) distinct de « paramètre invalide » (422) pour la CLI et les clients d'API
            raise HTTPException(404 if str(e).startswith("connecteur inconnu") else 422, str(e))
    return run


@app.get("/api/connectors/{cid}/mise-en-service")
async def connector_mes_state(cid: str, user=Depends(auth.require("sovra-admin", "conformite"))):
    _cid_dans_filiale(cid, user)
    return await _nexus(S["mes"].state)(cid)


@app.post("/api/connectors/{cid}/reconnaissance")
async def connector_recognize(cid: str, user=Depends(auth.require("sovra-admin"))):
    """Lecture du catalogue de la base (tables attendues seulement) et classement des opérations du kit."""
    _cid_dans_filiale(cid, user)
    from .connectors.reconnaissance import recognize_sql

    async def go():
        cfg = tools.REGISTRY.base_cfg(cid)
        if "sql" not in (cfg.get("modes") or {}):
            raise ConnectorError("ce kit n'a pas de mode SQL : utilisez l'apprentissage sur une réponse réelle")
        draft = await S["store"].get_object("connecteur_brouillon", cid) or {}
        if draft.get("substitutions"):  # la reconnaissance tient compte des substitutions déjà proposées
            cfg = tools.REGISTRY.candidate(cid, {"mode": "sql", "substitutions": draft["substitutions"]}).cfg
        res = await asyncio.to_thread(recognize_sql, cid, cfg, tools.REGISTRY.catalog)
        await audit.record("connecteur.reconnaissance", user.get("name"), cid, pretes=len(res["pretes"]))
        return res
    return await _nexus(go)()


@app.post("/api/connectors/{cid}/apprentissage")
async def connector_learn(cid: str, body: LearnReq, user=Depends(auth.require("sovra-admin"))):
    """Appelle une opération sur le système réel et propose sa correspondance (aperçus masqués). N'applique rien."""
    _cid_dans_filiale(cid, user)
    from .connectors.reconnaissance import learn_operation

    async def go():
        base = tools.REGISTRY.base_cfg(cid)
        mode = body.mode or base.get("mode_conseille")
        c = tools.REGISTRY.candidate(cid, {"mode": mode})
        res = await learn_operation(c, body.operation, body.parametres, user, body.essai_externe)
        await audit.record("connecteur.apprentissage", user.get("name"), cid, operation=body.operation,
                           champs=len(res["correspondance"]))
        return {**res, "mode": mode}
    return await _nexus(go)()


@app.put("/api/connectors/{cid}/brouillon")
async def connector_draft(cid: str, body: DraftReq, user=Depends(auth.require("sovra-admin"))):
    _cid_dans_filiale(cid, user)
    return await _nexus(S["mes"].save_draft)(cid, body.model_dump(), user)


@app.post("/api/connectors/{cid}/recette")
async def connector_recette(cid: str, body: RecetteReq = RecetteReq(), user=Depends(auth.require("sovra-admin"))):
    _cid_dans_filiale(cid, user)
    return await _nexus(S["mes"].recette)(cid, user, body.essai_externe)


@app.post("/api/connectors/{cid}/activation")
async def connector_activation(cid: str, body: ActivationReq, user=Depends(auth.require("sovra-admin"))):
    _cid_dans_filiale(cid, user)
    return await _nexus(S["mes"].request)(cid, body.recette_id, body.motif, user)


@app.get("/api/connectors/{cid}/script-extraction", response_class=PlainTextResponse)
async def connector_extraction(cid: str, dossier: str = "/echange/sovra", base: str = "A_RENSEIGNER",
                               user=Depends(auth.require("sovra-admin"))):
    _cid_dans_filiale(cid, user)
    from .connectors.extraction import script

    async def go():
        live = await S["store"].get_object("connecteur_config", cid) or await S["store"].get_object("connecteur_brouillon", cid) or {}
        return script(cid, tools.REGISTRY.base_cfg(cid), dossier, base, live.get("substitutions"))
    return await _nexus(go)()


@app.get("/api/connectors/{cid}/modele")
async def connector_model_export(cid: str, user=Depends(auth.require("sovra-admin"))):
    _cid_dans_filiale(cid, user)
    m = await _nexus(S["mes"].export_model)(cid)
    await audit.record("connecteur.modele_exporte", user.get("name"), cid)
    return m


@app.post("/api/connectors/{cid}/modele")
async def connector_model_import(cid: str, body: dict, user=Depends(auth.require("sovra-admin"))):
    _cid_dans_filiale(cid, user)
    return await _nexus(S["mes"].import_model)(cid, body, user)


RAPPRO_ROLES = ("sovra-admin", "conformite", "responsable", "analyste-risque")


class RapproCfg(BaseModel):
    id: str = ""
    operateur: str
    banque: str
    compte_miroir: str
    tolerance_jours: int = 1
    montant: str = "brut"
    seuil_alerte: int = 0
    actif: bool = True
    motif_reference: str = ""
    max_references: int = 300


def _rappro_visible(x, user):
    """Groupe multi-filiales : configurations et rapports de SA filiale seulement (historique de comptes)."""
    return not groupe.actif() or (x or {}).get("filiale") == groupe.filiale_de(user)


@app.get("/api/rapprochements")
async def rappro_list(user=Depends(auth.require(*RAPPRO_ROLES))):
    return {"configurations": [c for c in await S["rappro"].configs() if _rappro_visible(c, user)], "rapports": [
        {k: v for k, v in r.items() if k != "details"} for r in await S["rappro"].reports(limit=60)
        if _rappro_visible(r, user)]}


@app.get("/api/rapprochements/{rid}/{jour}")
async def rappro_report(rid: str, jour: str, user=Depends(auth.require(*RAPPRO_ROLES))):
    r = await S["store"].get_object("rapprochement", f"{rid}:{jour}")
    if not r or not _rappro_visible(r, user):
        raise HTTPException(404, "Rapport introuvable")
    return r


@app.put("/api/rapprochements")
async def rappro_config(body: RapproCfg, user=Depends(auth.require("sovra-admin", "conformite"))):
    _cid_dans_filiale(body.operateur, user)
    _cid_dans_filiale(body.banque, user)
    rid = re.sub(r"[^a-z0-9_-]", "", str(body.id or body.operateur or "").lower())[:40]   # même règle que la sauvegarde
    ancien = await S["store"].get_object("rapprochement_config", rid) if rid else None
    if ancien and not _rappro_visible(ancien, user):   # jamais la reprise d'une configuration d'une autre filiale
        raise HTTPException(404, "Rapprochement inconnu")
    return await _nexus(S["rappro"].save_config)(body.model_dump(), user)


@app.post("/api/rapprochements/{rid}/execution")
async def rappro_run(rid: str, jour: str = "", user=Depends(auth.require("sovra-admin", "conformite", "responsable"))):
    from datetime import date as _d, timedelta as _td
    cfg = await S["store"].get_object("rapprochement_config", rid)
    if cfg and not _rappro_visible(cfg, user):
        raise HTTPException(404, "Rapprochement inconnu")
    return await _nexus(S["rappro"].run)(rid, jour or str(_d.today() - _td(days=1)), user)


# ── API OpenAI-compatible (consommée via la passerelle CORTEX) ───────────────
@app.get("/v1/models")
async def v1_models(user=Depends(auth.current_user)):
    ids = ["sovra-knowledge"] + [f"sovra-agent-{a['id']}" for a in agents.available(user["roles"])]
    return {"object": "list", "data": [{"id": i, "object": "model", "owned_by": settings.BRAND} for i in ids]}


@app.post("/v1/chat/completions")
async def v1_chat(body: dict, user=Depends(auth.current_user)):
    model = body.get("model", "sovra-knowledge")
    aid, mode = ("generaliste", "rag") if model == "sovra-knowledge" else (model.removeprefix("sovra-agent-"), "agent")
    msgs = [{"role": m["role"], "content": m["content"] if isinstance(m.get("content"), str) else
             " ".join(p.get("text", "") for p in m.get("content") or [] if isinstance(p, dict))}
            for m in body.get("messages", []) if m.get("role") in ("user", "assistant")]
    meta = body.get("metadata") or {}
    # L'identité ne se choisit pas : seul le champ « user » transmis par la passerelle est retenu, préfixé, pour
    # séparer les quotas et les traces des utilisateurs de la conversation (il ne vaut jamais une identité réelle).
    run_user = dict(user)
    if user.get("passerelle") and body.get("user"):
        run_user["sub"] = "conversation:" + str(body["user"])[:64]
    gen = S["runner"].run(aid, msgs, run_user, meta.get("collection"), mode)
    cid, created = f"chatcmpl-{new_id()}", int(time.time())

    def chunk(delta, finish=None):
        return {"id": cid, "object": "chat.completion.chunk", "created": created, "model": model,
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}

    def sources_md(srcs):
        return "\n\n**Sources**\n" + "\n".join(
            f"[{s['n']}] {s['titre']}" + (f" — {s['section']}" if s.get("section") else "") for s in srcs) if srcs else ""

    if body.get("stream"):
        async def stream():
            async for ev in gen:
                if ev["type"] == "token":
                    yield f"data: {json.dumps(chunk({'content': ev['text']}), ensure_ascii=False)}\n\n"
                elif ev["type"] == "sources" and ev["sources"]:
                    yield f"data: {json.dumps(chunk({'content': sources_md(ev['sources'])}), ensure_ascii=False)}\n\n"
                elif ev["type"] == "error":
                    yield f"data: {json.dumps(chunk({'content': '⚠ ' + ev['message']}), ensure_ascii=False)}\n\n"
            yield f"data: {json.dumps(chunk({}, 'stop'))}\n\ndata: [DONE]\n\n"
        return StreamingResponse(stream(), media_type="text/event-stream")
    text, srcs = "", []
    async for ev in gen:
        if ev["type"] == "token":
            text += ev["text"]
        elif ev["type"] == "sources":
            srcs = ev["sources"]
        elif ev["type"] == "error":
            text += "⚠ " + ev["message"]
    return {"id": cid, "object": "chat.completion", "created": created, "model": model,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text + sources_md(srcs)},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}}


# ── Console web (SPA) ────────────────────────────────────────────────────────
if (settings.STATIC_DIR / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=settings.STATIC_DIR / "assets"), name="assets")

@app.exception_handler(404)
async def spa_fallback(request: Request, exc):
    p = request.url.path
    if p.startswith(("/api/", "/v1/")):
        return JSONResponse({"detail": getattr(exc, "detail", "Introuvable")}, status_code=404)
    f = settings.STATIC_DIR / p.lstrip("/")
    if p != "/" and f.is_file() and settings.STATIC_DIR in f.resolve().parents:
        return FileResponse(f)
    idx = settings.STATIC_DIR / "index.html"
    if idx.exists():
        return FileResponse(idx, headers={"Cache-Control": "no-cache"})
    return JSONResponse({"detail": "Console non construite"}, status_code=404)
