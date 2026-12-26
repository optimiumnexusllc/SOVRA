"""SOVRA Core — surveillance en temps réel des flux (fraude / LCB-FT).

Sources : opérations des connecteurs NEXUS interrogées à intervalle régulier (SWIFT, cartes, core
banking…) ou sujets Kafka (CDC Debezium). Chaque nouvelle opération est évaluée :
  • score de fraude explicable (AUGUR) ;
  • règle de fractionnement (plusieurs opérations juste sous un seuil, même donneur, même fenêtre) ;
  • filtrage du donneur / bénéficiaire sur les listes de sanctions (capacité lcbft.filtrage).
Au-delà du seuil d'alerte : alerte diffusée en direct dans la console. Au-delà du seuil de proposition
(ou correspondance sanctions) : proposition d'action soumise au contrôle quatre yeux — jamais exécutée.
"""
import os
import asyncio
import json
import logging
import time
from collections import defaultdict, deque
from datetime import datetime

from . import scoring
from .connectors.core import ConnectorError, dig
from .connectors.simulation import generate
from . import audit
from .store import new_id

log = logging.getLogger("sovra.surveillance")
SERVICE = {"sub": "surveillance", "name": "Surveillance SOVRA",
           "roles": ["sovra-admin", "conformite", "analyste-risque", "conseiller"]}
DEFAULTS = {"seuils": {"alerte": 0.45, "proposition": 0.75},
            "regles": {"fractionnement": {"seuil": 10000, "marge": 0.1, "nb_min": 3, "fenetre_h": 24},
                       "pays_banque": "CI", "filtrage_sanctions": True,
                       "taux_conversion": {"EUR": 1, "XOF": 0.001524, "XAF": 0.001524, "USD": 0.92}}}


def _hour(date_str):
    try:
        return datetime.fromisoformat(str(date_str).replace("Z", "+00:00")).hour if "T" in str(date_str) else 12
    except ValueError:
        return 12


class Surveillance:
    def __init__(self, store, registry, cfg=None, demo=False, cases=None):
        cfg = cfg or {}
        self.store, self.registry, self.demo, self.cases = store, registry, demo, cases
        self.seuils = {**DEFAULTS["seuils"], **(cfg.get("seuils") or {})}
        self.regles = {**DEFAULTS["regles"], **(cfg.get("regles") or {})}
        self.sources = cfg.get("sources") or ([{"nom": "démonstration", "demo": True, "intervalle_s": 6}] if demo else [])
        self.active = bool(cfg.get("actif", demo)) and bool(self.sources)
        self.history = defaultdict(deque)  # donneur → [(t, montant_eur)]
        self.seen = set()
        self.sanctions_cache = {}
        self.status = {s["nom"]: {"etat": "en attente", "derniere_lecture": None, "operations": 0, "erreur": None}
                       for s in self.sources}
        self.tasks = []

    # ── cycle de vie ─────────────────────────────────────────────────────────
    def start(self):
        if self.active:
            self.tasks = [asyncio.create_task(self._loop(s)) for s in self.sources]

    async def stop(self):
        for t in self.tasks:
            t.cancel()

    async def _loop(self, src):
        from . import groupe
        if groupe.actif():  # alertes et dossiers de cette source : rattachés à la filiale de son connecteur
            c = self.registry.connectors.get(src.get("connecteur")) if self.registry else None
            groupe.FILIALE.set(src.get("filiale") or (self.registry.filiale_de(c) if c else None) or groupe.siege())
        st = self.status[src["nom"]]
        if src.get("kafka"):
            return await self._kafka(src, st)
        tick = 0
        while True:
            try:
                rows = self._demo_batch(tick) if src.get("demo") else await self.registry.call(
                    src["connecteur"], src["operation"], src.get("parametres") or {}, SERVICE)
                for r in rows:
                    await self.process(src["nom"], r)
                st.update(etat="actif", derniere_lecture=time.time(), operations=st["operations"] + len(rows), erreur=None)
            except ConnectorError as e:
                st.update(etat="erreur", erreur=str(e)[:200])
            except Exception as e:  # une source défaillante ne bloque pas les autres
                log.exception("source %s", src["nom"])
                st.update(etat="erreur", erreur=f"{type(e).__name__}: {e}"[:200])
            tick += 1
            await asyncio.sleep(float(src.get("intervalle_s", 60)))

    @staticmethod
    def decode_kafka(value, src):
        """Message Kafka → opération pivot. Gère l'enveloppe Debezium avec ou sans schéma, ignore les
        messages de suppression (tombstones, op=d) et, par défaut, les lectures d'instantané initial (op=r)."""
        if value is None:
            return None
        try:
            msg = json.loads(value)
        except (TypeError, ValueError):
            return None
        if isinstance(msg, dict) and isinstance(msg.get("payload"), dict) and "schema" in msg:
            msg = msg["payload"]  # convertisseur JSON avec schéma
        if not isinstance(msg, dict):
            return None
        op = msg.get("op")
        if op == "d" or (op == "r" and not src.get("inclure_instantane")):
            return None
        rec = {pivot: dig(msg, path) for pivot, path in (src.get("correspondance") or {}).items()}
        return rec if rec.get("reference") else None

    async def _kafka(self, src, st, consumer=None):
        """Consommation d'un sujet Kafka (ex. CDC Debezium du core banking)."""
        k = src["kafka"]
        if consumer is None:
            from aiokafka import AIOKafkaConsumer
            consumer = AIOKafkaConsumer(k["topic"], bootstrap_servers=k.get("serveurs") or os.environ.get("KAFKA_BOOTSTRAP", "ledger-kafka:9092"),
                                        group_id=k.get("groupe", "sovra-surveillance"), auto_offset_reset="latest",
                                        enable_auto_commit=True)
        await consumer.start()
        st.update(etat="actif")
        try:
            async for msg in consumer:
                rec = self.decode_kafka(msg.value, src)
                if rec:
                    await self.process(src["nom"], rec)
                st.update(derniere_lecture=time.time(), operations=st["operations"] + 1)
        finally:
            await consumer.stop()

    def _demo_batch(self, tick):
        rows = generate("message_swift", {"limite": 2, "t": tick}, "demo")
        for i, r in enumerate(rows):
            r["reference"] = f"{r['reference']}-{tick}-{i}"
            r["montant"] = round(r["montant"] / 40, 2)  # montants de démonstration réalistes
        if tick % 4 == 3:  # rafale de fractionnement toutes les ~25 s
            rows += [{"reference": f"FRAC{tick}-{j}", "type": "MT103", "date": datetime.now().isoformat(timespec="seconds"),
                      "montant": 9650 + 80 * j, "devise": "EUR", "donneur": "SARL Sahel Négoce",
                      "beneficiaire": "Global Trade LLC", "banque_receptrice": "CITIUS33", "sens": "emis"}
                     for j in range(3)]
        now = datetime.now().isoformat(timespec="seconds")
        if tick % 5 == 1:  # prise de contrôle de compte : virement de nuit, à l'étranger, vers un nouveau bénéficiaire
            rows.append({"reference": f"ATO{tick}", "type": "pacs.008", "date": now[:11] + "03:12:00", "montant": 4200,
                         "devise": "EUR", "donneur": "Mariam Sow", "beneficiaire": "R. Kovac", "banque_receptrice": "RZBAATWW",
                         "canal": "web", "nouveau_beneficiaire": True, "montant_moyen_30j": 300, "sens": "emis"})
        if tick % 7 == 2:  # exportateur régulier : alerte modérée, typiquement un faux positif
            rows += [{"reference": f"EXP{tick}-{j}", "type": "MT103", "date": now[:11] + "15:05:00", "montant": m,
                      "devise": "EUR", "donneur": "Ets Diallo & Fils", "beneficiaire": "Agri Import SAS",
                      "banque_receptrice": "BNPAFRPP", "canal": "web", "montant_moyen_30j": 1500, "sens": "emis"}
                     for j, m in enumerate((4000, 13000))]
        return rows

    # ── évaluation ───────────────────────────────────────────────────────────
    def _eur(self, r):
        rate = self.regles["taux_conversion"].get(str(r.get("devise") or "EUR").upper(), 1)
        return float(r.get("montant") or 0) * float(rate)

    async def _sanctions(self, name):
        if not name or not self.regles.get("filtrage_sanctions") or "lcbft.filtrage" not in self.registry.capabilities(SERVICE["roles"]):
            return []
        if name not in self.sanctions_cache:
            try:
                self.sanctions_cache[name] = (await self.registry.query("lcbft.filtrage", {"nom": name}, SERVICE))["resultats"]
            except ConnectorError:
                self.sanctions_cache[name] = []
        return self.sanctions_cache[name]

    async def process(self, source, r):
        ref = str(r.get("reference") or r.get("operation_id") or r.get("transaction_id") or "")
        if not ref or (source, ref) in self.seen:
            return None
        self.seen.add((source, ref))
        now, eur = time.time(), self._eur(r)
        who = r.get("donneur") or r.get("compte_id") or r.get("carte") or "?"
        hist = self.history[who]
        fr = self.regles["fractionnement"]
        while hist and hist[0][0] < now - fr["fenetre_h"] * 3600:
            hist.popleft()
        hist.append((now, eur))
        bic = str(r.get("banque_receptrice") or "")
        foreign = len(bic) >= 6 and bic[4:6].upper() != str(self.regles["pays_banque"]).upper()
        sc = await scoring.score({"montant": eur, "heure": _hour(r.get("date")), "pays_etranger": foreign,
                                  "nb_tx_24h": len(hist), "anciennete_compte_jours": r.get("anciennete_compte_jours", 1000),
                                  "canal": r.get("canal", "virement"),
                                  # transmis quand le connecteur les fournit (sinon : valeurs neutres du modèle)
                                  "nouveau_beneficiaire": r.get("nouveau_beneficiaire", False),
                                  "montant_moyen_30j": r.get("montant_moyen_30j")})
        score, motifs = sc["score"], [f"score de fraude {sc['niveau']} ({sc['score']:.0%})"] if sc["score"] >= self.seuils["alerte"] else []
        low = fr["seuil"] * (1 - fr["marge"])
        near = [e for _, e in hist if low <= e < fr["seuil"]]
        if len(near) >= fr["nb_min"]:
            motifs.append(f"fractionnement : {len(near)} opérations entre {low:,.0f} et {fr['seuil']:,.0f} € en "
                          f"{fr['fenetre_h']} h".replace(",", " "))
            score = max(score, 0.8)
        hits = []
        for name in {r.get("donneur"), r.get("beneficiaire")} - {None, ""}:
            hits += [dict(h, nom_controle=name) for h in await self._sanctions(name)]
        if hits:
            motifs.append(f"correspondance listes de sanctions : {hits[0].get('nom_controle')}")
            score = max(score, 0.95)
        if not motifs:
            return None
        niveau = "critique" if score >= 0.9 else "élevé" if score >= self.seuils["proposition"] else "modéré"
        alert = await self.store.add_alert({"id": new_id("al_"), "source": source, "reference": ref,
                                            "score": round(score, 3), "niveau": niveau, "motifs": motifs,
                                            "details": {"operation": r, "montant_eur": round(eur, 2),
                                                        "facteurs": sc["contributions"][:4], "sanctions": hits[:3],
                                                        "modele": sc["source"]}})
        if not alert:
            return None
        await audit.record("alerte.creation", SERVICE["name"], alert["id"], reference=ref, source=source,
                           score=alert["score"], niveau=niveau, regles=sorted({m.split(" ")[0] for m in motifs}),
                           empreinte_operation=audit.fp(r))
        case, new_case, to_critical = (None, True, False)
        if self.cases:  # regroupement en dossier d'enquête par entité
            case, new_case, to_critical = await self.cases.attach(alert, who, eur, bool(hits))
        # Mesure conservatoire proposée une fois par dossier (ouverture, ou passage en priorité critique),
        # et non à chaque alerte : le circuit quatre yeux reste lisible.
        if (score >= self.seuils["proposition"] or hits) and (new_case or to_critical):
            act = await self.store.create_approval({
                "id": new_id("act_"), "kind": "declaration_soupcon" if hits or len(near) >= fr["nb_min"] else "blocage_carte",
                "title": f"Analyse LCB-FT requise — opération {ref}",
                "summary": f"Alerte de surveillance ({niveau}) : " + " ; ".join(motifs) + ".",
                "payload": {"reference": ref, "montant": r.get("montant"), "devise": r.get("devise"),
                            "donneur": r.get("donneur"), "beneficiaire": r.get("beneficiaire"), "score": round(score, 2),
                            "dossier_id": case["id"] if case else None},
                "risk": "critique" if niveau == "critique" else "eleve", "requested_by": SERVICE["name"],
                "requested_by_id": "service:surveillance",   # aucune personne : tout humain habilité peut signer
                "assistant": "surveillance"})
            alert = await self.store.update_alert(alert["id"], action_id=act["id"])
            if case:
                await self.cases.event(case["id"], "mesure_proposee", SERVICE["name"], {
                    "demande_id": act["id"], "type": act["kind"], "titre": act["title"]})
        return alert
