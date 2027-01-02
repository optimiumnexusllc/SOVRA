"""SOVRA Core · MANDATE — circuit de décision : matrice de délégation, signatures, délais et escalade.

Chaque demande (proposition d'un assistant, mesure de surveillance, clôture de dossier, mise en production d'un
modèle…) reçoit, selon son type et son montant, une liste ordonnée de SIGNATURES requises (rôles habilités), une
ÉCHÉANCE selon son niveau de risque, puis s'ESCALADE à l'échéance (responsables, puis direction).
Règles invariantes :
  • le demandeur ne signe jamais sa propre demande ; une personne ne signe qu'une fois ;
  • rejet et approbation d'une demande critique : motif obligatoire ;
  • rien n'est jamais approuvé automatiquement : l'escalade élargit le cercle des signataires, elle ne décide pas ;
  • montant inconnu sur un type à paliers : palier le plus élevé (choix prudent).
La matrice par défaut est un EXEMPLE à adapter (fichier decisions.yaml).
"""
import asyncio
import copy
import logging
from datetime import datetime, timedelta, timezone

from . import audit, notifications

log = logging.getLogger("sovra.decisions")

DEFAUT = {
    "devise": "EUR",
    "taux_conversion": {"EUR": 1, "XOF": 1 / 655.957, "XAF": 1 / 655.957, "USD": 0.92},  # parité fixe EUR/FCFA
    "delais_h": {"critique": 4, "eleve": 24, "modere": 72, "faible": 120},
    "escalade": [{"roles": ["responsable"], "delai_facteur": 0.5},
                 {"roles": ["direction"], "delai_facteur": 0.5}],
    "motif_min": 10,
    "intervalle_escalade_s": 60,
    "regles": {
        "derogation_credit": [
            {"jusqua": 50000, "signatures": [["analyste-risque"]]},
            {"jusqua": 500000, "signatures": [["responsable"]]},
            {"signatures": [["responsable"], ["direction"]]}],
        "geste_commercial": [
            {"jusqua": 300, "signatures": [["conseiller", "responsable"]]},
            {"jusqua": 5000, "signatures": [["responsable"]]},
            {"signatures": [["responsable"], ["direction"]]}],
        "blocage_carte": [{"signatures": [["conformite", "analyste-risque"]], "delai_h": 1}],
        "declaration_soupcon": [
            {"jusqua": 150000, "signatures": [["conformite"]]},
            {"signatures": [["conformite"], ["responsable"]]}],
        "mise_a_jour_kyc": [{"signatures": [["conformite"]]}],
        "cloture_dossier": [{"signatures": [["conformite"]]}],
        "promotion_modele": [{"signatures": [["analyste-risque"]]}],
        "mission_etape": [{"signatures": [["conformite", "analyste-risque"]]}],
        "publication_assistant": [{"signatures": [["conformite"]]}],
        "publication_modele_mission": [{"signatures": [["conformite"]]}],
        "activation_outil_mcp": [{"signatures": [["conformite"]]}],
        "installation_pack": [{"signatures": [["conformite"]]}],
        "validation_reglementaire": [{"signatures": [["conformite"]]}],
        "profil_reglementaire": [{"signatures": [["conformite"], ["responsable", "direction"]]}],
        "activation_connecteur": [{"signatures": [["sovra-admin"], ["conformite", "direction"]]}],
        "retablissement_document": [{"signatures": [["conformite"]]}],
        # chaînes de traitement (app/chaines.py) : le montant est celui saisi par une personne
        "octroi_credit": [
            {"jusqua": 50000, "signatures": [["analyste-risque", "responsable"]]},
            {"jusqua": 500000, "signatures": [["responsable"]]},
            {"signatures": [["responsable"], ["direction"]]}],
        "reponse_reclamation": [
            {"jusqua": 5000, "signatures": [["responsable"]]},
            {"signatures": [["responsable"], ["direction"]]}],
        "revue_kyc": [{"signatures": [["conformite", "direction"]]}],
        "restructuration_credit": [
            {"jusqua": 50000, "signatures": [["analyste-risque", "responsable"]]},
            {"jusqua": 500000, "signatures": [["responsable"]]},
            {"signatures": [["responsable"], ["direction"]]}],
        "geste_fidelisation": [
            {"jusqua": 300, "signatures": [["responsable"]]},
            {"jusqua": 5000, "signatures": [["responsable"]]},
            {"signatures": [["responsable"], ["direction"]]}],
        "commande_fonds": [
            {"jusqua": 100000, "signatures": [["responsable", "direction"]]},
            {"signatures": [["responsable"], ["direction"]]}],
        # dépôt d'un état réglementaire : pas de montant ; une personne hors de la revue, puis la direction
        "depot_etat": [{"signatures": [["conformite", "responsable"], ["direction"]]}],
        "regularisation_comptable": [
            {"jusqua": 10000, "signatures": [["conformite", "direction"]]},
            {"signatures": [["conformite"], ["direction"]]}],
        # créance en souffrance (déclassement, dotation, passage en pertes) : une personne hors du dossier, puis la
        # direction — toujours deux signatures, quel que soit le montant
        "decision_creance": [{"signatures": [["conformite", "responsable"], ["direction"]]}],
        # mesure de liquidité (refinancement, emprunt, cession, ralentissement des crédits, ou aucune mesure face à
        # un minimum franchi) : une personne hors du dossier, puis la direction
        "decision_liquidite": [{"signatures": [["conformite", "responsable"], ["direction"]]}],
        # division des risques (réduction, garantie, cession, ou aucune mesure face à une limite dépassée) : une
        # personne hors du dossier, puis la direction
        "decision_grand_risque": [{"signatures": [["conformite", "responsable"], ["direction"]]}],
        # solvabilité (capital, mise en réserve, réduction des actifs pondérés, dette subordonnée, ou aucune mesure
        # face à un minimum franchi ou menacé) : une personne hors du dossier, puis la direction
        "decision_solvabilite": [{"signatures": [["conformite", "responsable"], ["direction"]]}],
        # test de résistance non tenu (plan de capital, concentration, liquidité, limites internes, plan de
        # redressement, ou aucune mesure / recalibrage du scénario) : une personne hors du dossier, puis la direction
        "decision_resistance": [{"signatures": [["conformite", "responsable"], ["direction"]]}],
        # transmission d'un rapport ou d'une déclaration réglementaire : une personne hors du dossier, puis la
        # direction (comme le dépôt d'un état)
        "decision_transmission": [{"signatures": [["conformite", "responsable"], ["direction"]]}],
        # risque de change (couverture, cession ou achat de devises, limite interne, ou aucune mesure face à une
        # limite dépassée) : une personne hors du dossier, puis la direction
        "decision_change": [{"signatures": [["conformite", "responsable"], ["direction"]]}],
        # risque de taux (swap, adossement, politique de taux, limite interne, chocs, ou aucune mesure face à un seuil
        # dépassé) : une personne hors du dossier, puis la direction
        "decision_taux": [{"signatures": [["conformite", "responsable"], ["direction"]]}],
        # risque opérationnel (contrôles, plan d'action, assurance, action disciplinaire ou judiciaire, révision de
        # l'exigence, ou aucune mesure face à un écart grave) : une personne hors du dossier, puis la direction
        "decision_operationnel": [{"signatures": [["conformite", "responsable"], ["direction"]]}],
        # concentration sectorielle ou géographique (plafonnement de la production, cession, garantie, limite interne,
        # ou aucune mesure face à une limite dépassée) : une personne hors du dossier, puis la direction
        "decision_concentration": [{"signatures": [["conformite", "responsable"], ["direction"]]}],
        # liquidité intrajournalière (titres à mobiliser, ordonnancement des paiements, ligne intrajournalière, seuil
        # interne, ou aucune mesure face à une insuffisance) : une personne hors du dossier, puis la direction
        "decision_intrajournalier": [{"signatures": [["conformite", "responsable"], ["direction"]]}],
        # ratio de levier (renforcement des fonds propres, réduction de l'exposition, correction de la déclaration, ou
        # aucune mesure face à un écart grave) : une personne hors du dossier, puis la direction
        "decision_levier": [{"signatures": [["conformite", "responsable"], ["direction"]]}],
        # coussins de fonds propres (suspension ou réduction d'une distribution, plan de conservation, renforcement du
        # CET1, ou aucune mesure face à un écart grave) : une personne hors du dossier, puis la direction
        "decision_coussins": [{"signatures": [["conformite", "responsable"], ["direction"]]}],
        # parties liées (régularisation par le conseil, réduction, alignement des conditions, déduction, ou aucune
        # mesure face à un écart grave) : une personne hors du dossier, puis la direction
        "decision_parties_liees": [{"signatures": [["conformite", "responsable"], ["direction"]]}],
        # immobilisations et participations (cession, demande de dérogation, renforcement des fonds propres, déduction,
        # ou aucune mesure face à un écart grave) : une personne hors du dossier, puis la direction
        "decision_immobilisations": [{"signatures": [["conformite", "responsable"], ["direction"]]}],
        # plan de redressement (adoption, remise au Secrétariat général de la COBAC, mise en œuvre, compte rendu, ou
        # aucune mesure face à un écart grave) : une personne hors du dossier, puis la direction
        "decision_redressement": [{"signatures": [["conformite", "responsable"], ["direction"]]}],
        # cyberincident (notification, point ou rapport au superviseur, saisine de la direction, ou aucune mesure face à
        # un écart grave) : une personne hors du dossier, puis la direction
        "decision_cyberincident": [{"signatures": [["conformite", "responsable"], ["direction"]]}],
        # plan de cybersécurité (remise à la Commission Bancaire, saisine de l'organe délibérant, ou aucune mesure face
        # à un écart grave) : une personne hors du dossier, puis la direction
        "decision_cybersecurite": [{"signatures": [["conformite", "responsable"], ["direction"]]}],
        # gouvernance (notification d'une nomination, saisine de l'organe délibérant, demande de dérogation, ou aucune
        # mesure face à un écart grave) : une personne hors du dossier, puis la direction
        "decision_dirigeants": [{"signatures": [["conformite", "responsable"], ["direction"]]}],
        "*": [{"signatures": [["conformite", "analyste-risque", "responsable"]]}],
    },
}
LIBELLES_ROLES = {"sovra-admin": "administrateur", "conseiller": "conseiller", "analyste-risque": "analyste risques",
                  "conformite": "conformité", "responsable": "responsable", "direction": "direction",
                  "data-scientist": "data scientist", "sovra-user": "collaborateur"}
# Libellés des types de demande : source UNIQUE, servie à la console par /api/decisions/matrice
LIBELLES_TYPES = {
    "derogation_credit": "Dérogation crédit", "declaration_soupcon": "Déclaration de soupçon",
    "blocage_carte": "Blocage de carte", "geste_commercial": "Geste commercial", "mise_a_jour_kyc": "Mise à jour KYC",
    "cloture_dossier": "Clôture de dossier d'enquête", "promotion_modele": "Mise en production de modèle",
    "mission_etape": "Point de contrôle de mission", "publication_assistant": "Publication d'assistant (Studio)",
    "retablissement_document": "Rétablissement de document",
    "publication_modele_mission": "Publication de modèle de mission", "activation_outil_mcp": "Activation d'outil MCP",
    "installation_pack": "Installation de pack réglementaire", "validation_reglementaire": "Validation réglementaire",
    "profil_reglementaire": "Profil réglementaire", "activation_connecteur": "Mise en service de connecteur",
    "octroi_credit": "Octroi de crédit", "reponse_reclamation": "Réponse à réclamation", "revue_kyc": "Revue KYC",
    "restructuration_credit": "Rééchelonnement de crédit", "geste_fidelisation": "Geste de fidélisation",
    "commande_fonds": "Commande de fonds", "regularisation_comptable": "Régularisation comptable",
    "depot_etat": "Dépôt d'un état réglementaire", "decision_creance": "Décision sur une créance en souffrance",
    "decision_liquidite": "Mesure de liquidité réglementaire",
    "decision_grand_risque": "Mesure de division des risques",
    "decision_solvabilite": "Mesure de solvabilité",
    "decision_resistance": "Mesure issue d'un test de résistance",
    "decision_transmission": "Transmission d'un rapport réglementaire",
    "decision_change": "Mesure de risque de change",
    "decision_taux": "Mesure de risque de taux",
    "decision_operationnel": "Mesure de risque opérationnel",
    "decision_concentration": "Mesure de concentration sectorielle",
    "decision_intrajournalier": "Mesure de liquidité intrajournalière",
    "decision_levier": "Mesure de ratio de levier",
    "decision_coussins": "Mesure sur les coussins et les distributions",
    "decision_parties_liees": "Mesure sur un engagement envers une partie liée",
    "decision_immobilisations": "Mesure sur les immobilisations et participations",
    "decision_redressement": "Mesure sur le plan de redressement",
    "decision_cyberincident": "Mesure sur un cyberincident majeur",
    "decision_cybersecurite": "Mesure sur le plan de cybersécurité",
    "decision_dirigeants": "Mesure sur la gouvernance (administrateurs et dirigeants)",
    "autre": "Action", "*": "Autres demandes"}


def now():
    return datetime.now(timezone.utc)


def parse_ts(v):
    return v if isinstance(v, datetime) else datetime.fromisoformat(str(v))


def merge(cfg):
    out = copy.deepcopy(DEFAUT)
    for k, v in (cfg or {}).items():
        if k == "regles":
            out["regles"].update(v or {})
        elif isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k].update(v)
        else:
            out[k] = v
    return out


def check_matrix(m):
    """Contrôle de cohérence de la matrice (au chargement) : paliers croissants, dernier palier ouvert."""
    errs = []
    for kind, paliers in m["regles"].items():
        seuils = [p.get("jusqua") for p in paliers]
        if seuils[-1] is not None:
            errs.append(f"{kind} : le dernier palier doit être sans plafond")
        if [s for s in seuils[:-1] if s is None]:
            errs.append(f"{kind} : seul le dernier palier peut être sans plafond")
        bornes = [s for s in seuils if s is not None]
        if bornes != sorted(bornes):
            errs.append(f"{kind} : paliers non croissants")
        for p in paliers:
            if not p.get("signatures") or any(not s for s in p["signatures"]):
                errs.append(f"{kind} : palier sans signataire")
    if errs:
        raise ValueError("matrice de délégation invalide : " + " ; ".join(errs))
    return m


class Decisions:
    def __init__(self, store, cfg=None, demo=False, interval=None):
        self.store, self.demo = store, demo
        self.cfg = copy.deepcopy(cfg or {})  # matrice de base (decisions.yaml) ; le profil validé s'applique dessus
        self.m = check_matrix(merge(cfg))
        self.base_m = self.m          # decisions.yaml seul : matrice d'une filiale sans profil validé
        self.matrices = {}            # groupe multi-filiales : matrice validée de chaque filiale (hors siège)
        self.interval = interval or float(self.m.get("intervalle_escalade_s", 60))
        self._task = None
        self.hooks = {}  # type de demande → coroutine (avant validation finale, puis après décision)

    def matrice(self, filiale=None):
        """Matrice de délégation d'une filiale : celle de son profil validé ; le siège garde la matrice historique."""
        from . import groupe
        if not groupe.actif() or filiale in (None, groupe.siege()):
            return self.m
        return self.matrices.get(filiale) or self.base_m

    def apply_profile(self, mx, filiale=None):
        """Applique la devise, les taux et les paliers du profil réglementaire VALIDÉ par-dessus decisions.yaml.
        Contrôle de cohérence complet avant bascule : en cas d'erreur, la matrice en vigueur reste inchangée."""
        cfg = copy.deepcopy(self.cfg)
        if mx:
            cfg["devise"] = mx["devise"]
            cfg["taux_conversion"] = {**(cfg.get("taux_conversion") or {}), **(mx.get("taux_conversion") or {})}
            cfg["regles"] = {**(cfg.get("regles") or {}), **(mx.get("regles") or {})}
        m = check_matrix(merge(cfg))
        if mx:  # taux du profil exprimés dans SA devise : ils remplacent entièrement ceux de l'exemple
            m["taux_conversion"] = dict(mx.get("taux_conversion") or m["taux_conversion"])
        from . import groupe
        if groupe.actif() and filiale not in (None, groupe.siege()):
            self.matrices[filiale] = m
        else:
            self.m = m
        return m

    # ── Historique + journal d'audit (point d'entrée unique) ─────────────────
    async def _event(self, aid, type_, auteur, contenu=None):
        from . import groupe
        e = await self.store.add_approval_event(aid, type_, auteur, contenu)
        a = await self.store.get_approval(aid)
        # sous-chaîne d'audit de la filiale DE LA DEMANDE (l'escalade tourne en tâche de fond, hors de toute requête)
        fil = {"filiale": (a or {}).get("filiale") or groupe.siege()} if groupe.actif() else {}
        if type_ == "decision":  # empreinte de la décision enregistrée : contrôle croisé à la vérification
            await audit.record("decision.finale", auteur, aid, statut=(contenu or {}).get("statut"),
                               empreinte=audit.decision_fp(a), **fil)
        else:
            await audit.record(f"decision.{type_}", auteur, aid, empreinte=audit.fp(contenu or {}), **fil)
        await self._notify(aid, type_, contenu or {})
        return e

    async def _notify(self, aid, type_, c):
        """Qui doit agir maintenant ? Les signataires attendus, les rôles d'escalade, puis le demandeur."""
        a = await self.store.get_approval(aid)
        if not a:
            return
        titre, lien = a.get("title") or "Demande", f"decisions?id={aid}"
        nxt = next((s for s in a.get("signatures") or [] if not s.get("par")), None)
        if type_ in ("planification", "signature") and a.get("status") == "en_attente" and nxt:
            rang = (a["signatures"].index(nxt) + 1)
            await notifications.notify("decision.a_signer", f"À signer : {titre}",
                                       f"Signature {rang}/{len(a['signatures'])} attendue · échéance {str(a.get('echeance'))[:16]}",
                                       roles=nxt["roles"], lien=lien, niveau="action", exclure=a.get("requested_by"),
                                       cle=f"sig:{aid}:{rang}", filiale=a.get("filiale"))
        elif type_ == "escalade":
            await notifications.notify("decision.escalade", f"Escaladée (niveau {c.get('niveau')}) : {titre}",
                                       "Délai dépassé : la demande vous est transmise.", roles=c.get("roles"),
                                       lien=lien, niveau="alerte", exclure=a.get("requested_by"),
                                       cle=f"esc:{aid}:{c.get('niveau')}", filiale=a.get("filiale"))
        elif type_ == "decision":
            st = {"approuvee": "approuvée", "rejetee": "rejetée"}.get(c.get("statut"), c.get("statut"))
            await notifications.notify("decision.finale", f"Décision : {titre} — {st}", a.get("comment") or "",
                                       nom=a.get("requested_by"), lien=lien,
                                       niveau="info" if c.get("statut") == "approuvee" else "alerte", cle=f"fin:{aid}", filiale=a.get("filiale"))

    # ── Planification d'une demande ──────────────────────────────────────────
    def amount(self, a):
        mx = self.matrice(a.get("filiale"))
        p = a.get("payload") or {}
        raw = p.get("montant", (p.get("details") or {}).get("montant") if isinstance(p.get("details"), dict) else None)
        try:
            v = abs(float(raw))
        except (TypeError, ValueError):
            return None, None
        dev = str(p.get("devise") or (p.get("details") or {}).get("devise") or mx["devise"]).upper()
        rate = mx["taux_conversion"].get(dev)
        if rate is None:
            return None, dev
        return round(v * float(rate), 2), dev

    def plan(self, a):
        mx = self.matrice(a.get("filiale"))
        paliers = mx["regles"].get(a["kind"]) or mx["regles"]["*"]
        montant, dev = self.amount(a)
        ia = (a.get("payload") or {}).get("montant_source") == "ia" and not mx.get("montant_ia_fiable")
        if len(paliers) == 1:
            palier, note = paliers[0], "règle unique"
        elif ia:   # le montant choisi par l'IA décide du nombre de signatures : jamais à la baisse (document piégé)
            palier = paliers[-1]
            note = "montant proposé par l'IA : palier le plus élevé appliqué (prudence)"
        elif montant is None:
            palier = paliers[-1]
            note = ("montant non renseigné" if dev is None else f"devise {dev} non convertible") + \
                " : palier le plus élevé appliqué (prudence)"
        else:
            palier = next(p for p in paliers if p.get("jusqua") is None or montant <= p["jusqua"])
            note = (f"montant {montant:,.0f} {mx['devise']} ≤ {palier['jusqua']:,.0f}" if palier.get("jusqua")
                    else f"montant {montant:,.0f} {mx['devise']} : palier supérieur").replace(",", " ")
        delai = palier.get("delai_h") or mx["delais_h"].get(a.get("risk") or "modere", 72)
        created = parse_ts(a.get("created_at") or now())
        return {"montant_ref": montant, "regle": f"{a['kind'] if a['kind'] in mx['regles'] else '*'} · {note}",
                "echeance": created + timedelta(hours=delai), "niveau_escalade": 0,
                "signatures": [{"roles": list(s), "par": None, "le": None, "commentaire": None} for s in palier["signatures"]]}

    async def ensure(self, a):
        """Planifie une demande qui ne l'est pas encore (nouvelle, ou antérieure à la mise à niveau)."""
        if a.get("signatures") is not None or a.get("status") != "en_attente":
            return a
        p = self.plan(a)
        upd = await self.store.update_approval_if(a["id"], None, **p)
        if upd:
            await self._event(a["id"], "planification", "SOVRA", {
                "regle": p["regle"], "echeance": p["echeance"],
                "signatures": [s["roles"] for s in p["signatures"]]})
            return upd
        return await self.store.get_approval(a["id"])  # planifiée entre-temps par une autre instance

    # ── Habilitation ─────────────────────────────────────────────────────────
    def escalation_roles(self, a):
        return [r for lvl in self.matrice(a.get("filiale"))["escalade"][:a.get("niveau_escalade") or 0] for r in lvl["roles"]]

    @staticmethod
    def meme_personne(ident, nom, user):
        """Comparaison sur l'identifiant stable quand il est connu ; sur le nom pour les demandes antérieures."""
        from . import groupe
        if ident and str(ident).startswith("nom:"):   # mission antérieure à 3.35 : demandeur connu par son nom
            return ident[4:] == user.get("name")
        if ident:
            return ident == groupe.identite(user)
        return nom is not None and nom == user.get("name")

    def est_demandeur(self, a, user):
        return self.meme_personne(a.get("requested_by_id"), a.get("requested_by"), user)

    def peut_consulter(self, a, user):
        """Besoin d'en connaître : une demande (déclaration de soupçon, blocage de carte…) n'est visible que de son
        demandeur, de ses signataires possibles (rôles des signatures et de l'escalade) et du contrôle."""
        roles = set(user.get("roles") or [])
        if roles & {"conformite", "sovra-admin"} or user.get("demo") or self.est_demandeur(a, user):
            return True
        sigs = a.get("signatures") or []
        if any(self.meme_personne(s.get("par_id"), s.get("par"), user) for s in sigs if s.get("par")):
            return True
        habilites = {r for s in sigs for r in s.get("roles") or []} | set(self.escalation_roles(a))
        return bool(roles & habilites)

    def eligibility(self, a, user):
        """(peut_signer, index_signature, raison)."""
        if a.get("status") != "en_attente":
            return False, None, "demande déjà traitée"
        if user.get("service") or user.get("passerelle"):   # compte technique : tous les rôles, aucune personne
            return False, None, "un compte technique (clé de service, passerelle) ne signe jamais une demande"
        if not self.demo and self.est_demandeur(a, user):
            return False, None, "principe des quatre yeux : vous êtes le demandeur"
        from . import groupe
        if groupe.actif() and not self.demo:  # cloisonnement : on signe pour SA filiale
            f = a.get("filiale") or groupe.siege()
            if f not in groupe.perimetre(user):
                return False, None, "demande d'une autre filiale"
            if f not in groupe.directes(user) and not groupe.config().get("signatures_groupe"):
                return False, None, (f"signature réservée aux collaborateurs de la filiale {f} "
                                     "(groupe.signatures_groupe pour l'ouvrir aux fonctions du groupe)")
        ids = (a.get("payload") or {}).get("intervenants_ids") or []
        if ids and not self.demo and groupe.identite(user) in ids:   # chaînes : qui a agi sur le dossier ne le décide pas
            return False, None, "séparation des tâches : vous êtes intervenu sur ce dossier"
        cause = (a.get("payload") or {}).get("mis_en_cause") or []
        if cause and not self.demo:
            from .chaines import Chaines
            if Chaines._mis_en_cause({"donnees": {"mis_en_cause": cause}}, user):
                return False, None, "séparation des tâches : vous êtes mis en cause par l'anomalie"
        sigs = a.get("signatures") or []
        if any(self.meme_personne(s.get("par_id"), s.get("par"), user) for s in sigs if s.get("par")) and not self.demo:
            return False, None, "vous avez déjà signé cette demande"
        roles, extra = set(user.get("roles") or []), set(self.escalation_roles(a))
        for i, s in enumerate(sigs):
            if s.get("par"):
                continue
            allowed = set(s["roles"]) | extra
            if roles & allowed:
                return True, i, "habilité" + (" (escalade)" if not roles & set(s["roles"]) else "")
            return False, None, "signature attendue : " + " ou ".join(LIBELLES_ROLES.get(r, r) for r in sorted(allowed))
        return False, None, "aucune signature restante"

    def decorate(self, a, user=None):
        due = a.get("echeance")
        late = a.get("status") == "en_attente" and due is not None and parse_ts(due) < now()
        out = {**a, "en_retard": late, "signatures_faites": sum(1 for s in a.get("signatures") or [] if s.get("par")),
               "signatures_requises": len(a.get("signatures") or [])}
        if user is not None:
            ok, _, why = self.eligibility(a, user)
            out.update(peut_signer=ok, raison=why)
        return out

    # ── Signature ─────────────────────────────────────────────────────────────
    async def sign(self, aid, user, decision, comment=""):
        if decision not in ("approuvee", "rejetee"):
            raise DecisionError(422, "Décision invalide")
        a = await self.store.get_approval(aid)
        if not a:
            raise DecisionError(404, "Demande introuvable")
        if a["status"] != "en_attente":
            raise DecisionError(409, "Demande déjà traitée")
        a = await self.ensure(a)
        ok, idx, why = self.eligibility(a, user)
        if not ok:
            raise DecisionError(403, why[0].upper() + why[1:])
        comment = (comment or "").strip()
        need = decision == "rejetee" or a.get("risk") == "critique"
        motif_min = self.matrice(a.get("filiale"))["motif_min"]  # matrice de la filiale de la demande
        if need and len(comment) < motif_min:
            raise DecisionError(422, f"Motif obligatoire ({motif_min} caractères minimum) pour "
                                     + ("un rejet" if decision == "rejetee" else "approuver une demande critique"))
        before = a["signatures"]
        sigs = copy.deepcopy(before)
        from . import groupe
        sigs[idx].update(par=user.get("name"), par_id=groupe.identite(user), le=now().isoformat(),
                         commentaire=comment or None, decision=decision)
        final = decision == "rejetee" or all(s.get("par") for s in sigs)
        hook = self.hooks.get(a["kind"])
        # 1. la signature est d'abord RÉSERVÉE (écriture conditionnelle) : deux signataires simultanés ne peuvent pas
        #    déclencher chacun l'effet de bord ; le perdant reçoit 409 avant toute action
        upd = await self.store.update_approval_if(aid, before, signatures=sigs)
        if not upd:
            raise DecisionError(409, "La demande a été modifiée entre-temps (autre signataire) : rechargez")
        # 2. effets de bord externes AVANT d'enregistrer la décision finale ; en cas d'échec, la signature est
        #    annulée et la demande reste en attente, inchangée
        if final and hook:
            try:
                await hook("avant", {**a, "status": decision, "decided_by": user.get("name"), "comment": comment})
            except BaseException:
                await self.store.update_approval_if(aid, sigs, signatures=before)
                raise
        await self._event(aid, "signature", user.get("name"), {
            "decision": decision, "rang": idx + 1, "sur": len(sigs), "roles": sigs[idx]["roles"], "commentaire": comment})
        if not final:
            return self.decorate(upd, user)
        res = await self.store.decide_approval_if(aid, sigs, decision, user.get("name"), comment)
        if res is None:  # reprise par l'instance de traitement entre-temps : une seule décision, jamais deux
            raise DecisionError(409, "Décision déjà reprise par l'instance de traitement : rechargez")
        await self._event(aid, "decision", user.get("name"), {"statut": decision})
        if hook:
            await hook("apres", res)
        return self.decorate(res, user)

    # ── Reprise d'une décision interrompue ────────────────────────────────────
    REPRISE_APRES_S = 900

    async def reprendre(self, a, delai_s=None):
        """Arrêt brutal entre la dernière signature (déjà enregistrée) et l'enregistrement de la décision : la demande
        restait « en attente » sans signature possible. L'instance de traitement termine le travail À L'IDENTIQUE.

        Garde-fous (revue 3.31) : délai de 15 min (signature encore en cours, horloges décalées) ; la demande est
        d'abord RÉSERVÉE par écriture conditionnelle (marque « reprise »), si bien qu'un signataire encore actif ne
        peut plus ni décider ni annuler ; la décision elle-même est conditionnelle (jamais deux décisions) ; si l'effet
        de bord échoue, seule la reprise qui tient la réservation annule la dernière signature."""
        sigs = a.get("signatures") or []
        rejet = next((s for s in sigs if s.get("decision") == "rejetee"), None)
        if not sigs or not (rejet or all(s.get("par") for s in sigs)) or any(s.get("reprise") for s in sigs):
            return None
        derniere = rejet or max(sigs, key=lambda s: s.get("le") or "")
        delai = self.REPRISE_APRES_S if delai_s is None else delai_s
        if derniere.get("le") and (now() - parse_ts(derniere["le"])).total_seconds() < delai:
            return None
        i = sigs.index(derniere)
        reserve = [dict(x) for x in sigs]
        reserve[i]["reprise"] = now().isoformat()
        if not await self.store.update_approval_if(a["id"], sigs, signatures=reserve):
            return None  # un signataire ou une autre instance a agi entre-temps
        decision, par = ("rejetee" if rejet else "approuvee"), derniere.get("par") or "SOVRA"
        auteur = f"SOVRA (reprise pour {par})"
        # la signature humaine n'avait pas été journalisée (arrêt avant) : elle l'est, marquée comme reprise
        await self._event(a["id"], "signature", par, {"decision": decision, "rang": i + 1, "sur": len(sigs),
                                                        "roles": derniere.get("roles"), "reprise": True})
        hook = self.hooks.get(a["kind"])
        if hook:
            try:
                await hook("avant", {**a, "signatures": reserve, "status": decision, "decided_by": par,
                                     "comment": derniere.get("commentaire")})
            except Exception as e:
                annule = [dict(x) for x in reserve]
                annule[i] = {"roles": annule[i]["roles"], "par": None, "le": None, "commentaire": None}
                await self.store.update_approval_if(a["id"], reserve, signatures=annule)
                await self._event(a["id"], "reprise_echec", auteur, {"erreur": str(e)[:200]})
                return "signature_annulee"

        async def finir():  # protégé de l'annulation (perte du rôle de traitement) : décision et effets « après »
            res = await self.store.decide_approval_if(a["id"], reserve, decision, par, derniere.get("commentaire"))
            if res is None:
                return None
            await self._event(a["id"], "decision", auteur, {"statut": decision, "reprise": True})
            if hook:
                await hook("apres", res)
            return decision
        return await asyncio.shield(finir())

    # ── Escalade ──────────────────────────────────────────────────────────────
    async def escalate_due(self):
        """Escalade les demandes échues d'un niveau. Idempotent ; sûr avec plusieurs instances (contrôle CAS)."""
        done = 0
        for a in await self.store.list_approvals("en_attente"):
            a = await self.ensure(a)
            try:
                if await self.reprendre(a):
                    continue
            except Exception:  # une reprise en échec n'empêche ni les autres reprises ni les escalades
                log.exception("reprise de la demande %s", a.get("id"))
            lvl = a.get("niveau_escalade") or 0
            mx = self.matrice(a.get("filiale"))
            if a.get("echeance") is None or parse_ts(a["echeance"]) > now() or lvl >= len(mx["escalade"]):
                continue
            step = mx["escalade"][lvl]
            base = mx["delais_h"].get(a.get("risk") or "modere", 72)
            due = now() + timedelta(hours=max(1.0, base * float(step.get("delai_facteur", 0.5))))
            upd = await self.store.update_approval_if(a["id"], a["signatures"], niveau_escalade=lvl + 1, echeance=due)
            if upd:
                done += 1
                await self._event(a["id"], "escalade", "SOVRA", {
                    "niveau": lvl + 1, "roles": step["roles"], "nouvelle_echeance": due})
        return done

    def start(self):
        if self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def _loop(self):
        while True:
            try:
                await self.escalate_due()
            except Exception:
                log.exception("escalade")
            await asyncio.sleep(self.interval)

    async def stop(self):
        if self._task:
            self._task.cancel()
            self._task = None  # redémarrable (rôle de traitement perdu puis repris)

    # ── Indicateurs ───────────────────────────────────────────────────────────
    async def indicators(self, user=None):
        from . import groupe
        rows = await self.store.list_approvals(filiale=groupe.filiale_de(user) if user else None)
        pending = [self.decorate(a, user) for a in rows if a["status"] == "en_attente"]
        decided = [a for a in rows if a["status"] != "en_attente" and a.get("decided_at") and a.get("echeance")]
        delays = [(parse_ts(a["decided_at"]) - parse_ts(a["created_at"])).total_seconds() / 3600 for a in decided]
        on_time = [parse_ts(a["decided_at"]) <= parse_ts(a["echeance"]) for a in decided]
        par_type = {}
        for a in decided:
            t = par_type.setdefault(a["kind"], {"decidees": 0, "dans_les_delais": 0})
            t["decidees"] += 1
            t["dans_les_delais"] += parse_ts(a["decided_at"]) <= parse_ts(a["echeance"])
        return {"en_attente": len(pending), "pour_moi": sum(1 for a in pending if a.get("peut_signer")),
                "en_retard": sum(1 for a in pending if a["en_retard"]),
                "escaladees": sum(1 for a in pending if a.get("niveau_escalade")),
                "delai_moyen_h": round(sum(delays) / len(delays), 1) if delays else None,
                "respect_delais": round(sum(on_time) / len(on_time), 3) if on_time else None,
                "par_type": par_type}


class DecisionError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message
