"""SOVRA Core — accès à CORTEX (LLM, embeddings, reranking) et moteur de démonstration."""
import asyncio
import contextvars
import hashlib
import json
import math
import random
import re

import httpx

from . import settings
from .sobriete import ADMISSION
from .store import normalize


def eur(x, dec=2):
    """Format monétaire français : 1 234,56 €"""
    s = f"{x:,.{dec}f}".replace(",", "\u202f").replace(".", ",")
    return s + " €"


def fnum(x):
    if isinstance(x, (int, float)):
        return f"{x:,.2f}".rstrip("0").rstrip(".").replace(",", "\u202f").replace(".", ",")
    return str(x)


class ThinkSplitter:
    """Sépare le raisonnement (<think>…</think>) du contenu dans un flux de jetons."""

    def __init__(self):
        self.buf, self.in_think = "", False

    def feed(self, text):
        self.buf += text
        out = []
        while self.buf:
            tag = "</think>" if self.in_think else "<think>"
            i = self.buf.find(tag)
            if i == -1:
                keep = len(tag) - 1  # un balisage peut être coupé entre deux paquets
                safe, self.buf = (self.buf[:-keep], self.buf[-keep:]) if len(self.buf) > keep else ("", self.buf)
                if safe:
                    out.append(("reasoning" if self.in_think else "token", safe))
                break
            if i:
                out.append(("reasoning" if self.in_think else "token", self.buf[:i]))
            self.buf = self.buf[i + len(tag):]
            self.in_think = not self.in_think
        return out

    def flush(self):
        rest, self.buf = self.buf, ""
        return [("reasoning" if self.in_think else "token", rest)] if rest else []


# Modèle imposé pour la durée d'une évaluation (comparaison de modèles candidats sur les questions de la banque)
MODELE = contextvars.ContextVar("sovra_modele_impose", default=None)


class LLM:
    """Client OpenAI-compatible vers la passerelle CORTEX."""

    def __init__(self):
        self.http = httpx.AsyncClient(base_url=settings.LLM_BASE_URL, timeout=600,
                                      headers={"Authorization": f"Bearer {settings.LLM_API_KEY}"})
        self.emb = httpx.AsyncClient(base_url=settings.EMBED_URL, timeout=300)
        self.tools_supported = True

    async def complete(self, messages, temperature=0.1, max_tokens=512, task="reponse"):
        modele = MODELE.get() if task == "reponse" and MODELE.get() else settings.MODEL_ROUTES.get(task, settings.CHAT_MODEL)
        body = {"model": modele, "messages": messages,
                "temperature": temperature, "max_tokens": max_tokens}
        for attempt in range(2):  # une reprise sur erreur passagère (la passerelle gère ensuite le modèle de secours)
            try:
                async with ADMISSION.place():  # file à priorités : un CPU modeste se partage
                    r = await self.http.post("/chat/completions", json=body)
                if r.status_code in (429, 502, 503, 504) and attempt == 0:
                    await asyncio.sleep(0.5)
                    continue
                break
            except httpx.TransportError:
                if attempt:
                    raise
                await asyncio.sleep(0.5)
        r.raise_for_status()
        txt = r.json()["choices"][0]["message"].get("content") or ""
        return re.sub(r"<think>.*?</think>", "", txt, flags=re.S).strip()

    async def stream(self, messages, tools=None, temperature=0.2, max_tokens=2048, user=None):
        """Produit des évènements : ('token'|'reasoning', texte), ('tool_calls', [...]), ('finish', raison)."""
        body = {"model": MODELE.get() or settings.CHAT_MODEL, "messages": messages, "stream": True,
                "temperature": temperature, "max_tokens": max_tokens}
        if tools:
            body["tools"], body["tool_choice"] = tools, "auto"
        if user:
            body["user"] = user
        calls, splitter, finish = {}, ThinkSplitter(), "stop"
        async with ADMISSION.place(), self.http.stream("POST", "/chat/completions", json=body) as r:
            if r.status_code >= 400:
                detail = (await r.aread()).decode()[:300]
                raise httpx.HTTPStatusError(f"CORTEX {r.status_code}: {detail}", request=r.request, response=r)
            async for line in r.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    ch = json.loads(data)["choices"][0]
                except (KeyError, IndexError, json.JSONDecodeError):
                    continue
                d = ch.get("delta") or {}
                if d.get("reasoning_content"):
                    yield ("reasoning", d["reasoning_content"])
                if d.get("content"):
                    for ev in splitter.feed(d["content"]):
                        yield ev
                for tc in d.get("tool_calls") or []:
                    slot = calls.setdefault(tc.get("index", 0), {"id": "", "name": "", "arguments": ""})
                    slot["id"] = tc.get("id") or slot["id"]
                    fn = tc.get("function") or {}
                    slot["name"] += fn.get("name") or ""
                    slot["arguments"] += fn.get("arguments") or ""
                finish = ch.get("finish_reason") or finish
        for ev in splitter.flush():
            yield ev
        if calls:
            yield ("tool_calls", [dict(v, id=v["id"] or f"call_{k}") for k, v in sorted(calls.items())])
        yield ("finish", finish)

    async def embed(self, texts):
        out = []
        for i in range(0, len(texts), 32):
            r = await self.emb.post("/embeddings", json={"model": "sovra-embed", "input": texts[i:i + 32]})
            r.raise_for_status()
            out += [d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d["index"])]
        return out

    async def rerank(self, query, texts):
        r = await self.emb.post(f"{settings.RERANK_URL}/rerank",
                                json={"query": query, "texts": texts, "truncate": True})
        r.raise_for_status()
        return {x["index"]: float(x["score"]) for x in r.json()}

    async def health(self):
        try:
            r = await self.http.get("/models", timeout=5)
            return r.status_code == 200
        except Exception:
            return False


# ─────────────────────────────────────────────────────────────────────────────
class DemoLLM:
    """Moteur de démonstration : aucun GPU, aucun modèle. Embeddings par hachage, réponses
    extractives sourcées et appels d'outils déterministes — pour présenter la plateforme."""

    tools_supported = True
    DIM = 384

    async def embed(self, texts):
        vecs = []
        for t in texts:
            v = [0.0] * self.DIM
            toks = normalize(t)
            grams = toks + [a + "_" + b for a, b in zip(toks, toks[1:])]
            for g in grams:
                h = int(hashlib.md5(g.encode()).hexdigest(), 16)
                v[h % self.DIM] += 1.0 if (h >> 9) & 1 else -1.0
                for pre in (g[:5],):  # robustesse morphologique (pluriels, flexions)
                    h2 = int(hashlib.md5(("p:" + pre).encode()).hexdigest(), 16)
                    v[h2 % self.DIM] += 0.5
            n = math.sqrt(sum(x * x for x in v)) or 1
            vecs.append([x / n for x in v])
        return vecs

    async def rerank(self, query, texts):
        q = set(normalize(query))
        return {i: len(q & set(normalize(t))) / (len(q) or 1) for i, t in enumerate(texts)}

    async def complete(self, messages, temperature=0.1, max_tokens=512, task="reponse"):
        return messages[-1]["content"][:200]

    async def health(self):
        return True

    async def stream(self, messages, tools=None, **_):
        last = messages[-1]
        tool_names = {t["function"]["name"] for t in (tools or [])}
        called = [tc["function"]["name"] for m in messages if m.get("tool_calls") for tc in m["tool_calls"]]
        if (last["role"] == "tool" and "rechercher_documents" in tool_names and called
                and "rechercher_documents" not in called and called[-1] in ("scorer_transaction", "simuler_pret", "scorer_credit")):
            topic = "signaux d'alerte vigilance déclaration de soupçon" if called[-1] == "scorer_transaction" \
                else "politique de crédit taux d'endettement apport dérogation"
            yield ("reasoning", "Je complète par les règles internes applicables.")
            esp = "conformite" if called[-1] == "scorer_transaction" else "credit"
            yield ("tool_calls", [{"id": "call_demo2", "name": "rechercher_documents",
                                   "arguments": json.dumps({"requete": topic, "espace": esp})}])
            yield ("finish", "tool_calls")
            return
        if last["role"] == "user" and tool_names:
            call = self._pick_tool(last["content"], tool_names)
            if call:
                calls = call if isinstance(call, list) else [call]
                yield ("reasoning", f"La demande relève de l'outil « {calls[0]['name']} ». Je l'appelle "
                                    "avant de répondre.")
                await asyncio.sleep(0.25)
                yield ("tool_calls", calls)
                yield ("finish", "tool_calls")
                return
        text = self._compose(messages)
        yield ("reasoning", "Je synthétise les éléments disponibles et je cite chaque source.")
        for w in re.split(r"(\s+)", text):
            yield ("token", w)
            await asyncio.sleep(0.012 + random.random() * 0.012)
        yield ("finish", "stop")

    def _pick_tool(self, q, names):
        ql = q.lower()
        nums = [float(x.replace(" ", "").replace(",", ".")) for x in
                re.findall(r"\d[\d ]*(?:[.,]\d+)?", ql)]
        if "simuler_pret" in names and re.search(r"pr[eê]t|cr[ée]dit|mensualit|emprunt|dossier|endettement|sur \d+ ans", ql):
            montant = next((n for n in nums if n >= 1000), 250000)
            taux = next((n for n in nums if 0 < n < 15), 3.6)
            duree = next((int(n) for n in nums if 5 <= n <= 30 and n != taux), 20)
            revenus = next((n for n in nums if 1000 <= n < montant / 10), 6000)
            args = {"montant": montant, "taux_annuel": taux, "duree_annees": duree, "revenus_mensuels": revenus}
            charges = re.search(r"(\d[\d ]*)\s*€?\s*/\s*mois", ql)
            if charges:
                args["charges_mensuelles"] = float(charges.group(1).replace(" ", ""))
            calls = [{"id": "call_demo", "name": "simuler_pret", "arguments": json.dumps(args)}]
            if "scorer_credit" in names:
                calls.append({"id": "call_demo_sc", "name": "scorer_credit", "arguments": json.dumps(args)})
            return calls if len(calls) > 1 else calls[0]
        if "verifier_iban" in names and ("iban" in ql or re.search(r"\b[a-z]{2}\d{2}[a-z0-9 ]{10,}", ql)):
            m = re.search(r"[A-Za-z]{2}\d{2}[A-Za-z0-9 ]{10,32}", q)
            return {"id": "call_demo", "name": "verifier_iban",
                    "arguments": json.dumps({"iban": (m.group(0) if m else "FR7630006000011234567890189")})}
        if "scorer_transaction" in names and re.search(r"fraud|transaction|paiement|suspect|virement|op[ée]ration", ql):
            montant = next((n for n in nums if n >= 50), 4800)
            return {"id": "call_demo", "name": "scorer_transaction", "arguments": json.dumps(
                {"montant": montant, "heure": 3, "pays_etranger": True, "nb_tx_24h": 7,
                 "anciennete_compte_jours": 45, "canal": "web"})}
        if "requete_sql" in names and re.search(r"sql|combien|total|top|classement|chiffre|encours|canal|canaux", ql):
            if re.search(r"encours|solde|segment", ql):
                sql = ("SELECT k.segment, count(*) AS comptes, sum(c.solde) AS encours FROM iceberg.banque.comptes c "
                       "JOIN iceberg.banque.clients k ON c.client_id = k.client_id GROUP BY k.segment ORDER BY encours DESC")
            elif re.search(r"canal|canaux|op[ée]ration", ql):
                sql = ("SELECT canal, count(*) AS operations, sum(montant) AS montant FROM iceberg.banque.operations "
                       "WHERE sens = 'debit' AND date >= '2026-10-29' GROUP BY canal ORDER BY operations DESC")
            else:
                sql = ("SELECT pays, count(*) AS clients FROM iceberg.banque.clients GROUP BY pays "
                       "ORDER BY clients DESC LIMIT 5")
            calls = [{"id": "call_demo", "name": "requete_sql", "arguments": json.dumps({"sql": sql})}]
            if "decrire_donnees" in names:
                calls.insert(0, {"id": "call_demo_cat", "name": "decrire_donnees", "arguments": "{}"})
            return calls if len(calls) > 1 else calls[0]
        if "interroger_systeme" in names:
            cid = (re.search(r"\b(CL\d{4,})\b", q, re.I) or [None, "CL204871"])[1].upper()
            rules = [(r"swift|mt103|pacs|virements? internationa", "swift.messages", {"limite": 5}),
                     (r"alerte|lcb|vigilance", "lcbft.alertes", {"client_id": cid}),
                     (r"solde|comptes? (du|de|d')", "compte.consulter", {"client_id": cid}),
                     (r"historique|derni[eè]res op[ée]rations", "operations.historique", {"compte_id": "1", "limite": 6}),
                     (r"momo|wallet|mobile money|orange money|wave", "wallet.statut", {"msisdn": "+2250700000000"}),
                     (r"bureau de cr[ée]dit|rapport de cr[ée]dit|\bbic\b", "credit.rapport", {"client_id": cid}),
                     (r"\bcarte\b", "carte.transactions", {"limite": 5})]
            calls = [{"id": f"call_sys{i}", "name": "interroger_systeme",
                      "arguments": json.dumps({"capacite": cap, "parametres": prm})}
                     for i, (rx, cap, prm) in enumerate(rules) if re.search(rx, ql)]
            if calls:
                return calls
        if "proposer_action" in names and re.search(r"\bpropose", ql):
            kind = ("declaration_soupcon" if "soupçon" in ql or "soupcon" in ql else "derogation_credit"
                    if "dérogation" in ql or "derogation" in ql else "mise_a_jour_kyc" if "kyc" in ql else "autre")
            amount = next((n for n in nums if n >= 1000), None)
            return {"id": "call_demo", "name": "proposer_action", "arguments": json.dumps(
                {**({"montant": amount, "devise": "EUR"} if amount else {}),
                 "type": kind, "titre": "Proposition : " + {"declaration_soupcon": "déclaration de soupçon",
                 "derogation_credit": "dérogation de crédit", "mise_a_jour_kyc": "mise à jour KYC"}.get(kind, "action"),
                 "niveau_risque": "eleve",
                 "justification": "Proposition préparée par l'agent à partir des étapes précédentes de l'instruction."})}
        if "rechercher_documents" in names:
            return {"id": "call_demo", "name": "rechercher_documents", "arguments": json.dumps({"requete": q})}
        return None

    def _compose(self, messages):
        tool_msgs = [m for m in messages if m["role"] == "tool"]
        question = next((m["content"] for m in reversed(messages) if m["role"] == "user"
                         and not m["content"].startswith("[SOVRA]")), "")
        question = question.rsplit("\n\nQuestion : ", 1)[-1]  # la question seule, sans les extraits qui la précèdent
        parts = []
        for tm in tool_msgs:
            try:
                data = json.loads(tm["content"])
            except Exception:
                continue
            parts.append(self._render_tool(data, question))
        ctx = next((m["content"] for m in messages if m["role"] == "user" and "Extraits documentaires" in
                    m["content"]), "")
        if ctx:
            parts.append(self._extractive(ctx, question))
        body = "\n\n".join(p for p in parts if p) or (
            "Je n'ai trouvé aucun élément dans la base documentaire pour répondre de façon sourcée. "
            "Pouvez-vous préciser la demande ou ajouter le document de référence dans **Connaissance** ?")
        return body + "\n\n> *Mode démonstration : réponse composée sans modèle de langage, " \
                      "à partir des sources et des outils réels de la plateforme.*"

    def _render_tool(self, d, question):
        kind = d.get("_outil")
        if kind == "rechercher_documents":
            ctx = "\n\n".join(f"[{s['n']}] ({s['titre']})\n{s['extrait']}" for s in d.get("resultats", []))
            return self._extractive("Extraits documentaires :\n" + ctx, question) if ctx else ""
        if kind == "simuler_pret":
            r = d
            txt = (f"### Simulation de prêt\n\n| Élément | Valeur |\n|---|---|\n"
                   f"| Capital emprunté | {eur(r['montant'], 0)} |\n| Taux nominal | {fnum(r['taux_annuel'])} % |\n"
                   f"| Durée | {fnum(r['duree_annees'])} ans |\n| **Mensualité (assurance incluse)** | "
                   f"**{eur(r['mensualite_totale'])}** |\n| Coût total du crédit | {eur(r['cout_total_credit'], 0)} |\n")
            if r.get("taux_endettement") is not None:
                ok = "✅ dans le seuil interne" if r["dans_le_seuil"] else "⚠️ au-delà du seuil interne"
                txt += (f"| Taux d'endettement | {fnum(r['taux_endettement'])} % ({ok}, seuil {fnum(r['seuil_endettement'])} %) |\n"
                        f"| Reste à vivre | {eur(r['reste_a_vivre'], 0)} |\n")
            return txt
        if kind == "verifier_iban":
            if d["valide"]:
                return (f"L'IBAN **{d['iban_formate']}** est **valide** (clé de contrôle ISO 13616 correcte). "
                        f"Pays : {d['pays']}" + (f", code banque {d['code_banque']}, guichet {d['code_guichet']}."
                                                 if d.get("code_banque") else "."))
            return f"L'IBAN fourni est **invalide** : {d['motif']}."
        if kind == "scorer_transaction":
            top = ", ".join(f"{c['libelle']} ({c['impact']:+.2f})" for c in d["contributions"][:3])
            return (f"### Analyse de la transaction\n\nScore de risque : **{d['score']:.0%}** — niveau "
                    f"**{d['niveau']}**. Décision recommandée : **{d['decision']}**.\n\n"
                    f"Principaux facteurs : {top}.")
        if kind == "scorer_credit":
            mot = "; ".join(d["motifs_defavorables"]) or "aucun facteur défavorable marquant"
            fav = "; ".join(d["facteurs_favorables"]) or "—"
            pol = " ".join(("✅ " if p["respectee"] else "⚠️ ") + f"{p['regle']} : {p['constat']}"
                           + (f" ({p['suite']})" if p.get("suite") else "") for p in d["politique"])
            return (f"### Score de risque du dossier\n\nClasse **{d['classe']}** — probabilité de défaut "
                    f"**{d['probabilite_defaut']:.1%}** ({d['points']:.0f} points). Proposition : **{d['proposition']}**.\n\n"
                    f"- Motifs défavorables : {mot}\n- Facteurs favorables : {fav}\n- Politique : {pol}\n"
                    + (("- Données non fournies, valeurs retenues à confirmer : "
                        + ", ".join(f"{k} = {v}" for k, v in d["donnees_manquantes"].items()) + "\n")
                       if d.get("donnees_manquantes") else "")
                    + f"\n_{d['avertissement']}_ Modèle : {d['source']}.")
        if kind == "requete_sql":
            cols, rows = d.get("colonnes", []), d.get("lignes", [])
            if not cols:
                return d.get("erreur", "")
            t = "| " + " | ".join(cols) + " |\n|" + "---|" * len(cols) + "\n"
            t += "\n".join("| " + " | ".join(fnum(x) if isinstance(x, float) else str(x) for x in r) + " |"
                            for r in rows[:10])
            return (f"### Résultat de la requête\n\nRequête exécutée ({d.get('source', '')}) :\n\n```sql\n{d.get('sql', '')}"
                    f"\n```\n\n{t}")
        if kind == "decrire_donnees":
            return ""
        if kind == "interroger_systeme":
            rows = d.get("resultats", [])
            label = d.get("capacite", "")
            if d.get("erreur"):
                return f"⚠ Système indisponible : {d['erreur']}"
            if not rows:
                return f"**{label}** — aucun résultat ({d.get('source')})."
            cols = [k for k in rows[0] if rows[0][k] not in (None, "")][:6]
            t = "| " + " | ".join(cols) + " |\n|" + "---|" * len(cols) + "\n"
            t += "\n".join("| " + " | ".join(fnum(r.get(c)) if isinstance(r.get(c), float) else str(r.get(c, ""))
                                         for c in cols) + " |" for r in rows[:6])
            mode = " — données simulées" if d.get("mode") == "simulation" else ""
            return f"### {label} · source {d.get('source')}{mode}\n\n{t}"
        if kind == "proposer_action":
            return (f"J'ai soumis l'action **{d['titre']}** au circuit de validation (réf. `{d['id']}`). "
                    "Elle ne sera exécutée qu'après approbation par un second collaborateur habilité.")
        return ""

    def _extractive(self, ctx, question):
        ctx = re.sub(r"⟦[^⟧]*⟧\n?", "", ctx)
        q = set(normalize(question))
        best = []
        for m in re.finditer(r"\[(\d+)\] \((.*?)\)\n(.*?)(?=\n\n\[\d+\] |\n\nQuestion :|\Z)", ctx, re.S):
            n, body = m.group(1), re.sub(r"(?<!\n)\n(?!\n)", " ", m.group(3))
            for s in re.split(r"(?<=[.!?:])\s+|\n+", body):
                s = s.strip(" -•*#")
                if len(s) < 30:
                    continue
                score = len(q & set(normalize(s))) / (len(q) or 1)
                best.append((score, s, n))
        best = [b for b in sorted(best, key=lambda x: -x[0]) if b[0] > 0][:4]
        if not best:
            return ""
        lines = [f"- {s.rstrip('.')} [{n}]." for _, s, n in best]
        return "D'après la documentation interne :\n\n" + "\n".join(lines)


def make_llm():
    return DemoLLM() if settings.DEMO else LLM()
