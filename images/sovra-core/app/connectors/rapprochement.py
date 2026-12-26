"""NEXUS — rapprochement mobile money : relevé de l'opérateur ↔ compte miroir (cantonnement) du core banking.

Chaque jour, pour chaque opérateur configuré, SOVRA lit (LECTURE SEULE) :
  • les transactions de la journée côté opérateur (capacité wallet.transactions : API ou relevé déposé) ;
  • les écritures du compte miroir côté banque (capacité operations.historique, sur la journée + la tolérance).
Il les apparie par la référence de l'opérateur (champ référence de l'écriture, ou référence trouvée dans le
libellé) et classe chaque flux :
  rapproche          même référence, même montant, même jour ;
  decale             même référence et montant, comptabilisé un autre jour (dans la tolérance) ;
  ecart_montant      même référence, montant différent (écart chiffré) ;
  doublon_banque     une référence comptabilisée plusieurs fois ;
  absent_banque      flux de l'opérateur abouti, sans écriture au compte miroir ;
  absent_operateur   écriture au compte miroir sans flux opérateur correspondant (ex. régularisation manuelle) ;
  non_definitif      flux en attente ou échoué chez l'opérateur (hors rapprochement, listé).

Sans relevé de la journée (relevé pas encore déposé, ou opérateur dont l'API ne liste pas les transactions,
comme MTN MoMo), SOVRA vérifie les écritures du compte miroir UNE PAR UNE auprès de l'opérateur (statut par
référence, plafonné et tracé) : écritures sur des transactions échouées, inconnues ou de montant différent sont
détectées ; les flux de l'opérateur absents de la banque ne peuvent l'être qu'avec le relevé. Le rapport est alors
marqué « partiel » et refait automatiquement dès que le relevé est déposé.
SOVRA ne passe AUCUNE écriture de régularisation : il produit le rapport, alerte et, le cas échéant, la
banque traite les écarts par ses circuits (une écriture corrective reste une action engageante, à quatre yeux).
"""
import re
import time
from collections import defaultdict
from datetime import date, timedelta

from .. import audit, notifications
from .core import ConnectorError
from .files import FichierAbsent

KIND_CFG, KIND_REP = "rapprochement_config", "rapprochement"
CATEGORIES = ["rapproche", "decale", "ecart_montant", "doublon_banque", "absent_banque", "absent_operateur", "non_definitif"]
ECARTS = {"ecart_montant", "doublon_banque", "absent_banque", "absent_operateur"}
DEFINITIFS = {"SUCCESSFUL", "SUCCESS", "SUCCES", "SUCCÈS", "REUSSI", "RÉUSSI", "COMPLETED", "TS", "OK", "VALIDE", "VALIDÉ",
              "SUCCEEDED", "200"}
SYSTEME = {"sub": "sovra-rapprochement", "name": "Rapprochement SOVRA", "roles": ["sovra-admin"]}


def mask_msisdn(v):
    s = re.sub(r"\s", "", str(v or ""))
    return s[:4] + "•" * max(len(s) - 7, 0) + s[-3:] if len(s) > 7 else s


def _amount(v):
    try:
        return abs(round(float(v), 2))
    except (TypeError, ValueError):
        return None


def match(op_rows, bank_rows, day, tolerance_jours=1, montant="brut"):
    """Appariement pur (testable) → {catégorie: [lignes]}, statistiques."""
    day = date.fromisoformat(str(day)[:10])
    out = defaultdict(list)
    defin, refs = [], {}
    for o in op_rows:
        st = str(o.get("statut") or "SUCCESSFUL").upper()
        if st not in DEFINITIFS:
            out["non_definitif"].append({"reference": o.get("reference"), "montant": _amount(o.get("montant")),
                                         "statut": o.get("statut"), "msisdn": mask_msisdn(o.get("msisdn"))})
            continue
        ref = str(o.get("reference") or "").strip()
        amt = _amount(o.get("montant"))
        if montant == "net" and amt is not None:
            amt = round(amt - (_amount(o.get("frais")) or 0), 2)
        defin.append((ref, amt, o))
        if ref:
            refs[ref] = (amt, o)
    pattern = re.compile("|".join(sorted((re.escape(r) for r in refs if len(r) >= 6), key=len, reverse=True))) if refs else None
    by_ref = defaultdict(list)
    for b in bank_rows:
        bd = str(b.get("date") or "")[:10]
        try:
            bdate = date.fromisoformat(bd)
        except ValueError:
            bdate = None
        if bdate and not (day <= bdate <= day + timedelta(days=tolerance_jours)):
            continue
        ref = str(b.get("reference") or "").strip()
        if ref not in refs and pattern:
            m = pattern.search(f"{b.get('libelle') or ''} {b.get('reference') or ''}")
            ref = m.group(0) if m else ""
        if ref in refs:
            by_ref[ref].append((bdate, b))
        else:
            out["absent_operateur"].append({"operation_id": b.get("operation_id"), "date": bd, "libelle": b.get("libelle"),
                                            "montant": _amount(b.get("montant"))})
    for ref, amt, o in defin:
        hits = by_ref.get(ref) or []
        base = {"reference": ref, "montant_operateur": amt, "msisdn": mask_msisdn(o.get("msisdn")), "type": o.get("type")}
        if not hits:
            out["absent_banque"].append(base)
            continue
        if len(hits) > 1:
            out["doublon_banque"].append({**base, "ecritures": [h[1].get("operation_id") for h in hits],
                                          "montant_banque": sum(_amount(h[1].get("montant")) or 0 for h in hits)})
            continue
        bdate, b = hits[0]
        bamt = _amount(b.get("montant"))
        line = {**base, "montant_banque": bamt, "date_banque": str(bdate) if bdate else None,
                "operation_id": b.get("operation_id")}
        if bamt is None or amt is None or abs(bamt - amt) > 0.005:
            out["ecart_montant"].append({**line, "ecart": round((bamt or 0) - (amt or 0), 2)})
        elif bdate and bdate != day:
            out["decale"].append(line)
        else:
            out["rapproche"].append(line)
    stats = {c: {"nombre": len(out[c]), "montant": round(sum((x.get("montant_operateur") or x.get("montant") or 0)
                                                               for x in out[c]), 2)} for c in CATEGORIES}
    total_op = round(sum(a or 0 for _, a, _ in defin), 2)
    total_bk = round(sum(_amount(b.get("montant")) or 0 for hs in by_ref.values() for _, b in hs)
                     + stats["absent_operateur"]["montant"], 2)
    return dict(out), {"categories": stats, "total_operateur": total_op, "total_banque": total_bk,
                       "difference": round(total_bk - total_op, 2),
                       "taux_rapprochement": round((stats["rapproche"]["nombre"] + stats["decale"]["nombre"])
                                                   / max(len(defin), 1), 4),
                       "nb_ecarts": sum(stats[c]["nombre"] for c in ECARTS)}


class Rapprochement:
    def __init__(self, store, registry):
        self.store, self.reg = store, registry

    async def _avec_filiale(self, rid, cfg):
        """Configuration antérieure à 3.35 (sans filiale) en mode groupe : filiale déduite de ses connecteurs (qui
        doivent concorder), puis enregistrée. Sinon elle serait invisible de tous et exécutée sans cloisonnement."""
        from .. import groupe
        if not groupe.actif() or cfg.get("filiale"):
            return cfg
        fil = {self.reg.filiale_de(self.reg.connectors[c]) for c in (cfg.get("operateur"), cfg.get("banque"))
               if c in self.reg.connectors}
        if len(fil) != 1:
            raise ConnectorError(f"rapprochement {rid} : connecteurs de filiales différentes ou inconnus — à reconfigurer")
        cfg = {**cfg, "filiale": next(iter(fil))}
        await self.store.put_object(KIND_CFG, rid, {k: v for k, v in cfg.items()
                                                   if k not in ("id", "owner", "created_at", "updated_at")})
        return cfg

    async def configs(self):
        out = []
        for c in await self.store.list_objects(KIND_CFG, 100):
            try:
                c = await self._avec_filiale(c.get("id"), c)
            except ConnectorError:
                pass
            out.append({k: v for k, v in c.items() if k not in ("owner", "created_at")})
        return out

    def _op_for(self, cid, capacite):
        c = self.reg.connectors.get(cid)
        if not c:
            raise ConnectorError(f"connecteur inconnu : {cid}")
        ops = [k for k, v in c.ops.items() if v["capacite"] == capacite]
        if not ops:
            raise ConnectorError(f"{c.cfg.get('nom')} n'offre pas la capacité {capacite} dans son mode actuel ({c.mode})")
        return ops[0]

    async def save_config(self, body, user):
        rid = re.sub(r"[^a-z0-9_-]", "", str(body.get("id") or body.get("operateur") or "").lower())[:40]
        if not rid:
            raise ConnectorError("identifiant requis")
        if not (self._ops_for(body["operateur"], "wallet.transactions") or self._ops_for(body["operateur"], "wallet.transaction")):
            raise ConnectorError("l'opérateur doit offrir un relevé (wallet.transactions) ou un statut par référence")
        if body.get("motif_reference"):
            try:
                re.compile(body["motif_reference"])
            except re.error as e:
                raise ConnectorError(f"motif de référence invalide : {e}")
        self._op_for(body["banque"], "operations.historique")
        if not str(body.get("compte_miroir") or "").strip():
            raise ConnectorError("compte miroir (cantonnement) requis")
        from .. import groupe
        filiale = None
        if groupe.actif():   # cloisonnement : la configuration appartient à la filiale de ses connecteurs
            fil = {self.reg.filiale_de(self.reg.connectors[cid]) for cid in (body["operateur"], body["banque"])
                   if cid in self.reg.connectors}
            filiale = next(iter(fil)) if len(fil) == 1 else None
            if len(fil) != 1 or (user.get("filiale") is not None and user["filiale"] != filiale):
                raise ConnectorError("connecteurs d'une autre filiale (ou de filiales différentes) : refusé")
        cfg = {"operateur": body["operateur"], "banque": body["banque"], "compte_miroir": str(body["compte_miroir"]).strip(),
               "filiale": filiale,
               "tolerance_jours": max(0, min(int(body.get("tolerance_jours", 1)), 5)),
               "montant": body.get("montant", "brut") if body.get("montant") in ("brut", "net") else "brut",
               "seuil_alerte": max(0, int(body.get("seuil_alerte", 0))), "actif": bool(body.get("actif", True)),
               "motif_reference": body.get("motif_reference") or None, "max_references": int(body.get("max_references") or 300),
               "modifie_par": user.get("name"), "modifie_le": audit.now()}
        await self.store.put_object(KIND_CFG, rid, cfg)
        await audit.record("rapprochement.configuration", user.get("name"), rid, compte=audit.fp(cfg["compte_miroir"]))
        return {"id": rid, **cfg}

    async def run(self, rid, day, user=None):
        cfg = await self.store.get_object(KIND_CFG, rid)
        if not cfg:
            raise ConnectorError("rapprochement inconnu")
        cfg = await self._avec_filiale(rid, cfg)
        day = str(date.fromisoformat(str(day)[:10]))
        # tâche quotidienne : agit pour la filiale de la configuration (le contrôle entre filiales s'applique)
        user = user or {**SYSTEME, "filiale": cfg.get("filiale"), "filiales": [cfg["filiale"]] if cfg.get("filiale") else []}
        t0 = time.perf_counter()
        bk_id = self._op_for(cfg["banque"], "operations.historique")
        bk_rows, m2 = await self.reg.call_meta(cfg["banque"], bk_id, {"compte_id": cfg["compte_miroir"], "depuis": day,
                                                                       "limite": 10000}, user)
        couverture, note, statuts = "complete", None, {}
        try:
            op_id = self._op_for(cfg["operateur"], "wallet.transactions")
            op_rows, m1 = await self.reg.call_meta(cfg["operateur"], op_id, {"date": day}, user)
        except (FichierAbsent, ConnectorError) as e:
            status_ops = self._ops_for(cfg["operateur"], "wallet.transaction")
            if not status_ops or (not isinstance(e, FichierAbsent) and "n'offre pas" not in str(e)):
                raise
            op_rows, statuts, m1 = await self._by_reference(cfg, status_ops, bk_rows, day, user)
            couverture = "partielle"
            note = (("Relevé du jour non déposé" if isinstance(e, FichierAbsent) else "L'opérateur ne fournit pas de liste "
                     "des transactions") + f" : {len(statuts)} écriture(s) de la banque vérifiée(s) une à une auprès de "
                    "l'opérateur. Les flux de l'opérateur absents de la banque ne sont détectables qu'avec le relevé.")
        lines, stats = match(op_rows, bk_rows, day, cfg["tolerance_jours"], cfg["montant"])
        if couverture == "partielle":
            for x in lines.get("absent_operateur", []):
                ref = self._ref_of(x, statuts)
                if ref:
                    x["statut_operateur"] = statuts[ref]
            stats["categories"]["absent_banque"]["non_verifiable"] = True
        simu = m1.get("mode") == "simulation" or m2.get("mode") == "simulation"
        rep = {"configuration": rid, "jour": day, "le": audit.now(), "par": user.get("name"), "filiale": cfg.get("filiale"),
               "couverture": couverture, "note": note,
               "sources": {"operateur": self.reg.connectors[cfg["operateur"]].cfg.get("nom"),
                           "banque": self.reg.connectors[cfg["banque"]].cfg.get("nom"), "simulation": simu},
               "lignes_lues": {"operateur": len(op_rows), "banque": len(bk_rows)}, **stats,
               "details": {c: v[:300] for c, v in lines.items()}, "duree_ms": int((time.perf_counter() - t0) * 1000)}
        await self.store.put_object(KIND_REP, f"{rid}:{day}", rep)
        await audit.record("rapprochement.execution", user.get("name"), f"{rid}:{day}", ecarts=stats["nb_ecarts"],
                           difference=stats["difference"])
        if stats["nb_ecarts"] > cfg.get("seuil_alerte", 0):
            await notifications.notify(
                "rapprochement.ecarts", f"Rapprochement {rep['sources']['operateur']} du {day} : {stats['nb_ecarts']} écart(s)",
                f"Différence {stats['difference']:,.0f} entre le compte miroir et le relevé opérateur."
                .replace(",", " ") + (" (données simulées)" if simu else ""),
                roles=["conformite", "responsable"], lien="connecteurs", niveau="alerte", cle=f"rappro:{rid}:{day}",
                filiale=cfg.get("filiale"))
        return rep

    def _ops_for(self, cid, capacite):
        c = self.reg.connectors.get(cid)
        return [k for k, v in (c.ops.items() if c else []) if v["capacite"] == capacite]

    @staticmethod
    def _ref_of(line, statuts):
        txt = f"{line.get('libelle') or ''} {line.get('operation_id') or ''}"
        return next((r for r in statuts if r and r in txt), None)

    async def _by_reference(self, cfg, status_ops, bk_rows, day, user):
        """Statut de chaque écriture du compte miroir auprès de l'opérateur (référence de l'écriture, ou extraite du
        libellé par le motif configuré). Plafonné ; chaque appel est tracé comme tout appel de connecteur."""
        motif = re.compile(cfg.get("motif_reference") or r"[A-Za-z0-9-]{8,}")
        refs = []
        for b in bk_rows:
            ref = str(b.get("reference") or "").strip()
            if not ref:
                m = motif.search(str(b.get("libelle") or ""))
                ref = m.group(0) if m else ""
            if ref and ref not in refs:
                refs.append(ref)
        refs = refs[:int(cfg.get("max_references", 300))]
        rows, statuts, meta = [], {}, {}
        for ref in refs:
            found = None
            for op in status_ops:  # ex. MTN : encaissements puis transferts
                try:
                    r, meta = await self.reg.call_meta(cfg["operateur"], op, {"reference": ref}, user)
                except ConnectorError:
                    continue
                if r:
                    found = r[0]
                    break
            statuts[ref] = (found or {}).get("statut") or "INCONNUE"
            if found:
                rows.append({**found, "reference": ref, "date": found.get("date") or day})
        return rows, statuts, meta

    async def reports(self, rid=None, limit=30):
        reps = [r for r in await self.store.list_objects(KIND_REP, 500) if not rid or r.get("configuration") == rid]
        return sorted(reps, key=lambda r: r.get("jour", ""), reverse=True)[:limit]

    async def daily(self):
        """Tâche quotidienne : rapproche la veille ; refait les trois derniers jours dont le rapport est partiel
        (relevé arrivé depuis) ou manquant."""
        done = 0
        for c in await self.configs():
            if not c.get("actif"):
                continue
            for k in (1, 2, 3):
                day = str(date.today() - timedelta(days=k))
                prev = await self.store.get_object(KIND_REP, f"{c['id']}:{day}")
                if prev and prev.get("couverture", "complete") == "complete":
                    continue
                try:
                    rep = await self.run(c["id"], day)
                    done += 1
                    if prev and rep.get("couverture") == "complete":
                        await audit.record("rapprochement.complete", "SOVRA", f"{c['id']}:{day}")
                except ConnectorError as e:
                    if k == 1:
                        await audit.record("rapprochement.echec", "SOVRA", c["id"], motif=str(e)[:200])
        return done
