"""SOVRA Core — persistance (PostgreSQL en production, mémoire en démonstration)."""
import base64
import asyncio
import threading
import json
import math
import re
import unicodedata
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from . import settings

VERROU_SCHEMA = 0x534F565241  # « SOVRA » : verrou consultatif des migrations du schéma
# Verrou de SESSION tenu par l'instance de traitement unique (scellement de l'audit, surveillance, escalades, envois…),
# même avec plusieurs processus (--workers) ou réplicas : sans lui, chaque processus scellait et notifiait en double.
VERROU_TRAITEMENT = 0x534F565254

SCHEMA = """
CREATE TABLE IF NOT EXISTS core_documents (
  id TEXT PRIMARY KEY, collection TEXT NOT NULL, espace TEXT NOT NULL, titre TEXT, source TEXT,
  mime TEXT, chunks INT DEFAULT 0, size_bytes BIGINT DEFAULT 0, status TEXT DEFAULT 'pret',
  created_by TEXT, created_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS core_chunks (
  id TEXT PRIMARY KEY, doc_id TEXT REFERENCES core_documents(id) ON DELETE CASCADE,
  collection TEXT, espace TEXT, section TEXT, titre TEXT, ord INT, text TEXT,
  tsv tsvector GENERATED ALWAYS AS (to_tsvector('french', coalesce(section,'') || ' ' || text)) STORED);
CREATE INDEX IF NOT EXISTS core_chunks_tsv ON core_chunks USING gin(tsv);
-- Passages chiffrés par filiale : recherche lexicale sur INDEX AVEUGLE (empreintes HMAC des mots, jamais les mots)
ALTER TABLE core_chunks ADD COLUMN IF NOT EXISTS jetons TEXT[];
CREATE INDEX IF NOT EXISTS core_chunks_jetons ON core_chunks USING gin(jetons);
-- Vecteurs des documents d'une filiale : chiffrés ici, jamais dans l'index vectoriel partagé
CREATE TABLE IF NOT EXISTS core_vecteurs (id TEXT PRIMARY KEY, coll TEXT NOT NULL, filiale TEXT NOT NULL,
  espace TEXT NOT NULL, doc_id TEXT, donnees BYTEA NOT NULL);
CREATE INDEX IF NOT EXISTS core_vecteurs_coll ON core_vecteurs(coll, doc_id);
CREATE INDEX IF NOT EXISTS core_chunks_coll ON core_chunks(collection, espace);
CREATE TABLE IF NOT EXISTS core_jobs (
  id TEXT PRIMARY KEY, filename TEXT, collection TEXT, espace TEXT, status TEXT, progress INT,
  message TEXT, doc_id TEXT, created_by TEXT, created_at TIMESTAMPTZ DEFAULT now(), updated_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS core_approvals (
  id TEXT PRIMARY KEY, kind TEXT, title TEXT, summary TEXT, payload JSONB, risk TEXT, status TEXT,
  requested_by TEXT, assistant TEXT, created_at TIMESTAMPTZ DEFAULT now(),
  decided_by TEXT, decided_at TIMESTAMPTZ, comment TEXT);
CREATE TABLE IF NOT EXISTS core_interactions (
  id TEXT PRIMARY KEY, user_id TEXT, assistant TEXT, question TEXT, latency_ms INT, sources INT,
  tools INT, status TEXT, created_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS core_connector_calls (
  id SERIAL PRIMARY KEY, connecteur TEXT, operation TEXT, utilisateur TEXT, duree_ms INT, lignes INT,
  erreur TEXT, created_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS core_eval_runs (
  id TEXT PRIMARY KEY, statut TEXT, score REAL, progression INT, total INT, jeu TEXT, erreur TEXT,
  resultats JSONB, created_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS core_alerts (
  id TEXT PRIMARY KEY, source TEXT, reference TEXT, score REAL, niveau TEXT, motifs JSONB, details JSONB,
  statut TEXT DEFAULT 'nouvelle', action_id TEXT, commentaire TEXT, traite_par TEXT,
  created_at TIMESTAMPTZ DEFAULT now(), UNIQUE (source, reference));
CREATE TABLE IF NOT EXISTS core_objects (
  kind TEXT NOT NULL, id TEXT NOT NULL, data JSONB NOT NULL, owner TEXT,
  created_at TIMESTAMPTZ DEFAULT now(), updated_at TIMESTAMPTZ DEFAULT now(), PRIMARY KEY (kind, id));
CREATE INDEX IF NOT EXISTS core_objects_recent ON core_objects(kind, updated_at DESC);
CREATE TABLE IF NOT EXISTS core_audit (
  seq BIGINT PRIMARY KEY, ts TEXT NOT NULL, type TEXT NOT NULL, acteur TEXT, objet TEXT,
  canon TEXT NOT NULL, hash TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS core_audit_objet ON core_audit(objet, seq);
CREATE INDEX IF NOT EXISTS core_audit_type ON core_audit(type, seq);
-- Groupe multi-filiales : sous-chaîne PAR FILIALE (extrait d'inspection vérifiable et COMPLET à lui seul)
ALTER TABLE core_audit ADD COLUMN IF NOT EXISTS filiale TEXT;
ALTER TABLE core_audit ADD COLUMN IF NOT EXISTS fil_seq BIGINT;
CREATE INDEX IF NOT EXISTS core_audit_filiale ON core_audit(filiale, seq);
CREATE TABLE IF NOT EXISTS core_audit_seals_filiales (
  filiale TEXT NOT NULL, fil_seq BIGINT NOT NULL, hash TEXT NOT NULL, ts TEXT NOT NULL, cle TEXT NOT NULL,
  signature TEXT NOT NULL, PRIMARY KEY (filiale, fil_seq, cle));
CREATE TABLE IF NOT EXISTS core_audit_seals (
  seq BIGINT NOT NULL, hash TEXT NOT NULL, ts TEXT NOT NULL, cle TEXT NOT NULL, signature TEXT NOT NULL,
  PRIMARY KEY (seq, cle));
-- Journal d'audit en AJOUT SEUL : toute modification ou suppression est refusée par la base.
-- (Un administrateur de la base peut désactiver ce déclencheur : le chaînage et les sceaux signés le révèlent.)
CREATE OR REPLACE FUNCTION core_audit_immuable() RETURNS trigger AS $$
BEGIN RAISE EXCEPTION 'journal d''audit SOVRA : ajout seul (% refusé)', TG_OP; END $$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS core_audit_immuable ON core_audit;
CREATE TRIGGER core_audit_immuable BEFORE UPDATE OR DELETE ON core_audit FOR EACH ROW EXECUTE FUNCTION core_audit_immuable();
DROP TRIGGER IF EXISTS core_audit_immuable_t ON core_audit;
CREATE TRIGGER core_audit_immuable_t BEFORE TRUNCATE ON core_audit FOR EACH STATEMENT EXECUTE FUNCTION core_audit_immuable();
DROP TRIGGER IF EXISTS core_audit_seals_immuable ON core_audit_seals;
CREATE TRIGGER core_audit_seals_immuable BEFORE UPDATE OR DELETE ON core_audit_seals FOR EACH ROW EXECUTE FUNCTION core_audit_immuable();
ALTER TABLE core_approvals ADD COLUMN IF NOT EXISTS filiale TEXT;
ALTER TABLE core_alerts ADD COLUMN IF NOT EXISTS filiale TEXT;
ALTER TABLE core_interactions ADD COLUMN IF NOT EXISTS filiale TEXT;
ALTER TABLE core_eval_runs ADD COLUMN IF NOT EXISTS modele TEXT;
ALTER TABLE core_eval_runs ADD COLUMN IF NOT EXISTS alias TEXT;
ALTER TABLE core_eval_runs ADD COLUMN IF NOT EXISTS jeu_banque BOOLEAN;
ALTER TABLE core_eval_runs ADD COLUMN IF NOT EXISTS latence_moyenne_ms INT;
ALTER TABLE core_approvals ADD COLUMN IF NOT EXISTS echeance TIMESTAMPTZ;
ALTER TABLE core_approvals ADD COLUMN IF NOT EXISTS niveau_escalade INT DEFAULT 0;
ALTER TABLE core_approvals ADD COLUMN IF NOT EXISTS montant_ref REAL;
ALTER TABLE core_approvals ADD COLUMN IF NOT EXISTS regle TEXT;
ALTER TABLE core_approvals ADD COLUMN IF NOT EXISTS signatures JSONB;
ALTER TABLE core_approvals ADD COLUMN IF NOT EXISTS requested_by_id TEXT;
CREATE TABLE IF NOT EXISTS core_approval_events (
  id SERIAL PRIMARY KEY, approval_id TEXT NOT NULL, type TEXT NOT NULL, auteur TEXT, contenu JSONB,
  created_at TIMESTAMPTZ DEFAULT now());
CREATE INDEX IF NOT EXISTS core_approval_events_a ON core_approval_events(approval_id, id);
ALTER TABLE core_alerts ADD COLUMN IF NOT EXISTS case_id TEXT;
ALTER TABLE core_alerts ADD COLUMN IF NOT EXISTS qualification TEXT;
ALTER TABLE core_documents ADD COLUMN IF NOT EXISTS sha256 TEXT;
ALTER TABLE core_documents ADD COLUMN IF NOT EXISTS version INT DEFAULT 1;
ALTER TABLE core_documents ADD COLUMN IF NOT EXISTS remplace TEXT;
ALTER TABLE core_documents ADD COLUMN IF NOT EXISTS remplace_par TEXT;
ALTER TABLE core_documents ADD COLUMN IF NOT EXISTS motif TEXT;
ALTER TABLE core_documents ADD COLUMN IF NOT EXISTS libere_par TEXT;
ALTER TABLE core_documents ADD COLUMN IF NOT EXISTS retablissement_demande TEXT;
ALTER TABLE core_connector_calls ADD COLUMN IF NOT EXISTS completude REAL;
ALTER TABLE core_connector_calls ADD COLUMN IF NOT EXISTS cle TEXT;
ALTER TABLE core_connector_calls ADD COLUMN IF NOT EXISTS filiale TEXT;
CREATE INDEX IF NOT EXISTS core_calls_user ON core_connector_calls(utilisateur, created_at);
CREATE INDEX IF NOT EXISTS core_calls_recent ON core_connector_calls(created_at);
ALTER TABLE core_documents ADD COLUMN IF NOT EXISTS retabli_par TEXT;
ALTER TABLE core_documents ADD COLUMN IF NOT EXISTS controle_version TEXT;
CREATE TABLE IF NOT EXISTS core_originaux (
  sha256 TEXT PRIMARY KEY, contenu BYTEA NOT NULL, octets BIGINT, created_at TIMESTAMPTZ DEFAULT now());
ALTER TABLE core_originaux ADD COLUMN IF NOT EXISTS compresse BOOLEAN DEFAULT false;
ALTER TABLE core_originaux ADD COLUMN IF NOT EXISTS stockage TEXT DEFAULT 'base';
ALTER TABLE core_originaux ADD COLUMN IF NOT EXISTS octets_stockes BIGINT;
CREATE TABLE IF NOT EXISTS core_cases (
  id TEXT PRIMARY KEY, entite TEXT NOT NULL, titre TEXT, statut TEXT NOT NULL, priorite TEXT NOT NULL,
  score_max REAL, montant_total REAL DEFAULT 0, nb_alertes INT DEFAULT 0, assigne_a TEXT, echeance TIMESTAMPTZ,
  qualification TEXT, motif_cloture TEXT, mission_id TEXT, demande_id TEXT, antecedents INT DEFAULT 0,
  created_at TIMESTAMPTZ DEFAULT now(), updated_at TIMESTAMPTZ DEFAULT now(), clos_le TIMESTAMPTZ, clos_par TEXT);
CREATE INDEX IF NOT EXISTS core_cases_entite ON core_cases(entite, statut);
CREATE TABLE IF NOT EXISTS core_case_events (
  id SERIAL PRIMARY KEY, case_id TEXT NOT NULL, type TEXT NOT NULL, auteur TEXT, contenu JSONB,
  created_at TIMESTAMPTZ DEFAULT now());
CREATE INDEX IF NOT EXISTS core_case_events_case ON core_case_events(case_id, id);
ALTER TABLE core_cases ADD COLUMN IF NOT EXISTS filiale TEXT;
CREATE INDEX IF NOT EXISTS core_cases_filiale ON core_cases(filiale, statut);
CREATE TABLE IF NOT EXISTS core_feedback (
  id SERIAL PRIMARY KEY, interaction_id TEXT, rating INT, comment TEXT, user_id TEXT,
  created_at TIMESTAMPTZ DEFAULT now());
"""


def _demandeur(a):
    """Identifiant stable du demandeur (quatre yeux), relevé dans la requête en cours s'il n'est pas fourni. Un compte
    technique (clé de service, passerelle : tous les rôles, aucune personne) ne demande jamais : la même personne
    pourrait ensuite signer avec son propre compte. Les demandes système portent un identifiant explicite."""
    from . import groupe
    if not a.get("requested_by_id") and a.get("requested_by") not in (None, "SOVRA"):
        if groupe.TECHNIQUE.get():
            raise PermissionError("un compte technique (clé de service, passerelle) ne crée pas de demande soumise aux "
                                  "quatre yeux : faites-la depuis la console, avec votre compte")
        a["requested_by_id"] = groupe.IDENTITE.get()
    return a


def _fil(x):
    """Filiale d'un objet créé (groupe multi-filiales) : celle de la requête ou de la tâche en cours."""
    from . import groupe
    if groupe.actif() and not x.get("filiale"):
        x["filiale"] = groupe.courante()
    return x


def _sql_fil():
    from . import groupe
    return groupe.siege() if groupe.actif() else None


def _mem_fil(x, filiale):
    from . import groupe
    return filiale is None or (x.get("filiale") or groupe.siege()) == filiale


# Contenus chiffrés PAR FILIALE (coffre.py) : ce qu'un administrateur de la base ne doit pas lire
CHIFFRES = {"trace": ("utilisateur", "question", "reponse", "evenements"), "conversation": ("titre", "messages"),
            # copies de la question et de la réponse (file d'examen des avis, lacunes documentaires) : même protection
            "retour": ("question", "reponse", "commentaire"), "lacune": ("question", "requete"),
            # dossiers des chaînes de traitement : données client, productions IA et chronologie
            "chaine_dossier": ("titre", "donnees", "productions", "chronologie")}


def _sceller(kind, data):
    if kind not in CHIFFRES:
        return data
    from . import groupe
    from .coffre import COFFRE
    if not groupe.actif():
        return data
    data = {**data, "filiale": data.get("filiale") or groupe.courante()}
    return COFFRE.sceller(data["filiale"], data, CHIFFRES[kind])


def _sceller_texte(filiale, texte):
    """Texte libre d'un utilisateur (question) : chiffré avec la clé de sa filiale quand elle en a une, comme la trace
    correspondante — un administrateur de la base ne lit pas en clair ce que la trace protège."""
    from . import groupe
    from .coffre import COFFRE, PREFIXE
    if not texte or not groupe.actif() or not COFFRE.actif(filiale):
        return texte
    return PREFIXE + base64.b64encode(COFFRE.chiffrer(filiale, texte.encode())).decode()


def _ouvrir_texte(texte):
    from .coffre import COFFRE, PREFIXE, CleAbsente, CoffreIndisponible
    if not isinstance(texte, str) or not texte.startswith(PREFIXE):
        return texte
    try:
        return COFFRE.dechiffrer(base64.b64decode(texte[len(PREFIXE):])).decode()
    except (CleAbsente, CoffreIndisponible):
        return "[illisible : clé de la filiale indisponible]"


def _ouvrir(obj):
    if obj and "chiffre" in obj:
        from .coffre import COFFRE
        return COFFRE.ouvrir(obj)
    return obj


def _proteger_passages(chunks):
    """Passages des documents d'une filiale qui a une clé : chiffrés, avec leurs jetons aveugles."""
    from . import groupe
    from .coffre import proteger_passages
    if not groupe.actif():
        return [(c, None) for c in chunks]
    return proteger_passages([(c, groupe.proprietaire(c["espace"])) for c in chunks])


def _requetes_aveugles(query, espaces):
    """Requête aveuglée pour CHAQUE filiale propriétaire des espaces interrogés (sa propre clé d'index)."""
    from . import groupe
    from . import coffre
    if not groupe.actif():
        return {}
    out = {}
    for f in {groupe.proprietaire(e) for e in espaces or []}:
        if coffre.COFFRE.actif(f):
            q = normalize(query)
            try:
                out[f] = coffre.COFFRE.jetons_requete(f, q)
            except coffre.CoffreIndisponible as e:  # recherche servie sans cette filiale, et c'est signalé
                coffre.signaler_degrade(f, e)
                continue
            if coffre.COFFRE.cles.get(f):  # passages indexés en 3.21 (empreintes entières) : encore trouvés
                out[f] += coffre.aveugler(coffre.cle_index(coffre.COFFRE, f), q)
    return out


def _ouvrir_et_verifier(query, scored, limit):
    """Passages chiffrés candidats : déchiffrés EN UN LOT (un appel au coffre par filiale en mode transit), puis
    vérifiés sur le texte. Les passages en clair passent tels quels."""
    from .coffre import ouvrir_passages, CoffreIndisponible, signaler_degrade
    scored = sorted(scored, key=lambda x: -x[1])[:limit * 5]
    idx = [i for i, r in enumerate(scored) if r[2].get("_aveugle")]
    try:
        ouverts = ouvrir_passages([scored[i][2] for i in idx])
    except CoffreIndisponible as e:
        for i in idx:
            signaler_degrade(groupe_proprietaire(scored[i][2].get("espace")), e)
        scored = [r for k, r in enumerate(scored) if k not in set(idx)]
        return _verifier_passages(query, scored, limit)
    for i, o in zip(idx, ouverts):
        scored[i] = (scored[i][0], scored[i][1], {**o, "_aveugle": True})
    return _verifier_passages(query, scored, limit)


def groupe_proprietaire(espace):
    from . import groupe
    return groupe.proprietaire(espace or "")


def _verifier_passages(query, resultats, limit):
    """Index par seaux : un seau regroupe plusieurs mots. Après déchiffrement, seuls les passages qui contiennent
    VRAIMENT des mots de la requête sont gardés, et leur score est recalculé sur le texte."""
    q = set(normalize(query))
    out = []
    for pid, score, c in resultats:
        if not c.get("_aveugle"):
            out.append((pid, score, c))
            continue
        mots = normalize((c.get("section") or "") + " " + (c.get("text") or ""))
        vrais = sum(1 for m in mots if m in q)
        if vrais:
            out.append((pid, vrais / (1 + len(mots) / 180.0), {k: v for k, v in c.items() if k != "_aveugle"}))
    return sorted(out, key=lambda x: -x[1])[:limit]


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def _plus(seconds):
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()


def _bail_libre(bail, instance):
    return not bail or bail.get("instance") == instance or bail.get("expire", "") < now_iso()


def new_id(prefix=""):
    return prefix + uuid.uuid4().hex[:16]


def normalize(text: str) -> list:
    t = unicodedata.normalize("NFKD", text.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    stop = {"le", "la", "les", "de", "des", "du", "un", "une", "et", "en", "a", "au", "aux", "pour", "par",
            "sur", "dans", "est", "que", "qui", "quoi", "quel", "quelle", "quels", "quelles", "ce", "cette",
            "il", "elle", "on", "nous", "vous", "ou", "ne", "pas", "plus", "se", "sa", "son", "ses", "d", "l"}
    words = [w for w in re.findall(r"[a-z0-9]+", t) if len(w) > 1 and w not in stop]
    return [w[:-1] if len(w) > 3 and w[-1] in "sx" else w for w in words]  # pluriels (racinisation minimale)


def _iso(d):
    """Dates en ISO 8601 (comme les renvoie PostgreSQL via _row) : comportement identique des deux stockages."""
    return {k: v.isoformat() if isinstance(v, datetime) else v for k, v in d.items()}


def _row(r):
    d = dict(r)
    for k, v in d.items():
        if isinstance(v, datetime):
            d[k] = v.isoformat()
        elif k in ("payload", "signatures") and isinstance(v, str):
            d[k] = json.loads(v)
    return d


# ─────────────────────────────────────────────────────────────────────────────
async def _base_modifiee(store):
    """Un document change de statut : les réponses documentaires en cache (sobriété) deviennent caduques."""
    from .sobriete import renouveler_generation
    await renouveler_generation(store)


class MemStore:
    """Stockage en mémoire (mode démonstration / tests)."""

    def __init__(self):
        self.docs, self.chunks, self.jobs, self.approvals = {}, {}, {}, {}
        self.interactions, self.feedback, self.calls, self.evals, self.alerts = [], [], [], {}, {}
        self.objects = {}
        self.cases, self.case_events = {}, []
        self.approval_events = []
        # verrou de FIL (pas asyncio) : la section critique ne cède jamais la main, et deux boucles d'évènements
        # (console de test et tâche de fond, ou deux fils) peuvent écrire ; un verrou asyncio partagé entre deux boucles
        # peut ne jamais réveiller l'attente (blocage)
        self.audit, self.seals, self._audit_lock = [], [], threading.Lock()

    async def prendre_role_traitement(self):
        return True  # un seul processus (démonstration, tests)

    async def toujours_elu(self):
        return True

    async def init(self):
        return None

    # Documents
    async def add_document(self, doc):
        doc.setdefault("created_at", now_iso())
        doc.setdefault("status", "pret")  # mêmes valeurs par défaut que PostgreSQL
        doc.setdefault("version", 1)
        self.docs[doc["id"]] = doc
        await _base_modifiee(self)

    async def update_document(self, doc_id, **kw):
        if doc_id in self.docs:
            self.docs[doc_id].update(kw)
        if "status" in kw:
            await _base_modifiee(self)

    async def list_documents(self, collection=None):
        out = [d for d in self.docs.values() if not collection or d["collection"] == collection]
        return sorted(out, key=lambda d: d["created_at"], reverse=True)

    async def delete_document(self, doc_id):
        self.docs.pop(doc_id, None)
        ids = [k for k, c in self.chunks.items() if c["doc_id"] == doc_id]
        for k in ids:
            self.chunks.pop(k)
        await _base_modifiee(self)
        return ids

    async def put_original(self, sha, data, octets=None, compresse=False, stockage="base", octets_stockes=None):
        self.originals = getattr(self, "originals", {})
        self.originals_meta = getattr(self, "originals_meta", {})
        if sha not in self.originals_meta:
            self.originals[sha] = bytes(data)
            self.originals_meta[sha] = {"octets": octets if octets is not None else len(data), "compresse": compresse,
                                        "stockage": stockage, "octets_stockes": octets_stockes or len(data)}

    async def get_original(self, sha):
        return getattr(self, "originals", {}).get(sha)

    async def get_original_meta(self, sha):
        return getattr(self, "originals_meta", {}).get(sha)

    async def delete_original(self, sha):
        getattr(self, "originals", {}).pop(sha, None)
        getattr(self, "originals_meta", {}).pop(sha, None)

    async def originals_stats(self):
        m = getattr(self, "originals_meta", {}).values()
        return {"nombre": len(m), "octets": sum(x["octets"] for x in m), "octets_stockes": sum(x["octets_stockes"] for x in m),
                "octets_en_base": sum(x["octets_stockes"] for x in m if x["stockage"] == "base")}

    async def list_originals(self, stockage, limit=1000):
        return [s for s, x in getattr(self, "originals_meta", {}).items() if x["stockage"] == stockage][:limit]

    async def mark_original_moved(self, sha, stockage):
        """Après copie vérifiée ailleurs : le contenu quitte la base, les métadonnées restent."""
        self.originals_meta[sha]["stockage"] = stockage
        self.originals[sha] = b""

    async def chunks_of(self, doc_id):
        from .coffre import ouvrir_passage
        return sorted((ouvrir_passage({k: v for k, v in c.items() if k not in ("_tokens", "jetons")})
                       for c in self.chunks.values() if c["doc_id"] == doc_id), key=lambda c: c["ord"])

    async def retire_chunks(self, doc_id):
        for k in [k for k, c in self.chunks.items() if c["doc_id"] == doc_id]:
            self.chunks.pop(k)

    async def add_chunks(self, chunks):
        for c0, jetons in _proteger_passages(chunks):
            c = dict(c0)
            c["_tokens"] = Counter(jetons) if jetons is not None else Counter(normalize((c.get("section") or "") + " " + c["text"]))
            c["jetons"] = jetons
            self.chunks[c["id"]] = c

    async def lexical_search(self, collection, query, limit=30, espaces=None):
        q = normalize(query)
        if not q:
            return []
        from . import groupe
        aveugles = _requetes_aveugles(query, espaces)
        pool = [c for c in self.chunks.values() if c["collection"] == collection
                and (not espaces or c["espace"] in espaces)
                and self.docs.get(c["doc_id"], {}).get("status") == "pret"]  # ni quarantaine ni version remplacée
        n = max(len(pool), 1)
        qs = set(q) | {t for v in aveugles.values() for t in v}
        df = Counter(t for c in pool for t in set(c["_tokens"]) if t in qs)
        scored = []
        for c in pool:
            s = 0.0
            ln = sum(c["_tokens"].values()) or 1
            qc = aveugles.get(groupe.proprietaire(c["espace"]), []) if c.get("jetons") is not None else q
            for t in qc:
                tf = c["_tokens"].get(t, 0)
                if tf:
                    idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
                    s += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * ln / 180))
            if s > 0:
                p = {k: v for k, v in c.items() if k not in ("_tokens", "jetons")}
                if c.get("jetons") is not None:
                    p["_aveugle"] = True
                scored.append((c["id"], s, p))
        return _ouvrir_et_verifier(query, scored, limit)

    async def collections(self):
        agg = defaultdict(lambda: {"documents": 0, "chunks": 0, "espaces": set()})
        for d in self.docs.values():
            if d.get("status") != "pret":
                continue
            a = agg[d["collection"]]
            a["documents"] += 1
            a["chunks"] += d.get("chunks", 0)
            a["espaces"].add(d["espace"])
        return [{"name": k, "documents": v["documents"], "chunks": v["chunks"],
                 "espaces": sorted(v["espaces"])} for k, v in agg.items()]

    # Jobs
    async def create_job(self, job):
        job.update(created_at=now_iso(), updated_at=now_iso())
        self.jobs[job["id"]] = job

    async def update_job(self, job_id, **kw):
        if job_id in self.jobs:
            self.jobs[job_id].update(kw, updated_at=now_iso())

    async def list_jobs(self, limit=30):
        return sorted(self.jobs.values(), key=lambda j: j["created_at"], reverse=True)[:limit]

    # Objets génériques (assistants du studio, missions, traces d'exécution)
    async def put_object(self, kind, oid, data, owner=None):
        data = _sceller(kind, data)
        objs = self.objects
        prev = objs.get((kind, oid))
        objs[(kind, oid)] = {"data": json.loads(json.dumps(data)), "owner": owner if prev is None else prev["owner"],
                             "created_at": prev["created_at"] if prev else now_iso(), "updated_at": now_iso()}
        return await self.get_object(kind, oid)

    async def get_object(self, kind, oid):
        o = self.objects.get((kind, oid))
        return _ouvrir({**o["data"], "id": oid, "owner": o["owner"], "created_at": o["created_at"],
                        "updated_at": o["updated_at"]}) if o else None

    async def list_objects(self, kind, limit=100, owner=None):
        keys = [k for k, o in self.objects.items()
                if k[0] == kind and (owner is None or o["owner"] == owner)]
        out = [await self.get_object(*k) for k in keys]
        return sorted(out, key=lambda o: o["updated_at"], reverse=True)[:limit]

    async def delete_object(self, kind, oid):
        return self.objects.pop((kind, oid), None) is not None

    async def create_object_if_absent(self, kind, oid, data):
        """Création atomique : False si l'objet existe déjà (jamais écrasé)."""
        if (kind, oid) in self.objects:
            return False
        await self.put_object(kind, oid, data)
        return True

    async def list_objects_filtre(self, kind, statuts=None, egal=None, au_plus=None):
        """Objets SANS limite de nombre, filtrés sur des champs en clair (statut, égalités, borne supérieure)."""
        out = []
        for (k, oid), o in list(self.objects.items()):
            x = o["data"]
            if k != kind or (statuts and x.get("statut") not in statuts):
                continue
            if any(str(x.get(c)) != str(v) for c, v in (egal or {}).items()):
                continue
            if au_plus and not (x.get(au_plus[0]) and str(x[au_plus[0]]) <= str(au_plus[1])):
                continue
            out.append(await self.get_object(k, oid))
        return out

    async def put_object_si_bail(self, kind, oid, data, instance):
        """Écriture CONDITIONNELLE : seulement si le bail de l'objet appartient toujours à « instance »."""
        o = self.objects.get((kind, oid))
        if not o or (o["data"].get("bail") or {}).get("instance") != instance:
            return None
        return await self.put_object(kind, oid, data)

    async def claim_object(self, kind, oid, instance, ttl_s, statut="en_cours"):
        """Bail exclusif sur un objet dans l'état « statut » (missions, envois) : pris si libre, expiré ou déjà à nous."""
        o = self.objects.get((kind, oid))
        if not o or o["data"].get("statut") != statut or not _bail_libre(o["data"].get("bail"), instance):
            return False
        o["data"]["bail"] = {"instance": instance, "expire": _plus(ttl_s)}
        o["updated_at"] = now_iso()
        return True

    async def purge_objects(self, kind, before_iso):
        old = [k for k, o in self.objects.items() if k[0] == kind and o["updated_at"] < before_iso]
        for k in old:
            self.objects.pop(k)
        return len(old)

    # Approbations
    async def create_approval(self, a):
        _fil(a)
        _demandeur(a)
        a.setdefault("created_at", now_iso())
        a.setdefault("status", "en_attente")
        self.approvals[a["id"]] = a
        return a

    async def list_approvals(self, status=None, filiale=None, limit=None):
        """Sans limite par défaut : l'escalade et les indicateurs doivent voir TOUTES les demandes en attente."""
        out = [a for a in self.approvals.values() if (not status or a["status"] == status) and _mem_fil(a, filiale)]
        return sorted(out, key=lambda a: a["created_at"], reverse=True)[:limit]

    async def get_approval(self, aid):
        return self.approvals.get(aid)

    async def decide_approval(self, aid, status, user, comment):
        a = self.approvals[aid]
        a.update(status=status, decided_by=user, decided_at=now_iso(), comment=comment)
        return a

    async def decide_approval_if(self, aid, expected_signatures, status, user, comment):
        """Décision CONDITIONNELLE : seulement si la demande est encore en attente avec exactement ces signatures
        (ni deux décisions, ni décision sur une signature annulée entre-temps)."""
        a = self.approvals[aid]
        if a.get("status") != "en_attente" or a.get("signatures") != expected_signatures:
            return None
        a.update(status=status, decided_by=user, decided_at=now_iso(), comment=comment)
        return dict(a)

    async def update_approval_if(self, aid, expected_signatures, **kw):
        """Mise à jour conditionnelle (contrôle de concurrence) : échoue si les signatures ont changé entre-temps
        ou si la demande n'est plus en attente."""
        a = self.approvals[aid]
        if a.get("status") != "en_attente" or a.get("signatures") != expected_signatures:
            return None
        a.update(json.loads(json.dumps(_iso(kw), default=str)))
        return dict(a)

    async def add_approval_event(self, aid, type_, auteur, contenu=None):
        e = {"id": len(self.approval_events) + 1, "approval_id": aid, "type": type_, "auteur": auteur,
             "contenu": json.loads(json.dumps(contenu or {}, default=str)), "created_at": now_iso()}
        self.approval_events.append(e)
        return e

    async def list_approval_events(self, aid):
        return [dict(e) for e in self.approval_events if e["approval_id"] == aid]

    # Journal d'audit chaîné (ajout seul)
    async def append_audit(self, build, filiale=None):
        """build(seq, hash_precedent[, fil_seq, hash_precedent_filiale]) → entrée complète. Une écriture à la fois."""
        with self._audit_lock:
            last = self.audit[-1] if self.audit else None
            if filiale:
                lf = next((e for e in reversed(self.audit) if e.get("filiale") == filiale and e.get("fil_seq")), None)
                e = build((last["seq"] if last else 0) + 1, last["hash"] if last else None,
                          (lf["fil_seq"] if lf else 0) + 1, lf["hash"] if lf else None)
                e["filiale"] = filiale
            else:
                e = build((last["seq"] if last else 0) + 1, last["hash"] if last else None)
            self.audit.append(e)
            return dict(e)

    async def audit_tetes_filiales(self):
        out = {}
        for e in self.audit:
            if e.get("fil_seq"):
                out[e["filiale"]] = {"fil_seq": e["fil_seq"], "hash": e["hash"]}
        return out

    async def add_seal_filiale(self, s):
        self.seals_fil = getattr(self, "seals_fil", [])
        self.seals_fil.append(dict(s))
        return s

    async def list_seals_filiales(self, filiale=None):
        return [dict(s) for s in getattr(self, "seals_fil", []) if filiale is None or s["filiale"] == filiale]

    async def list_audit(self, after_seq=0, limit=5000, objet=None, type_=None):
        rows = [e for e in self.audit if e["seq"] > after_seq and (objet is None or e["objet"] == objet)
                and (type_ is None or e["type"] == type_)]
        return [dict(e) for e in rows[:limit]]

    async def audit_head(self):
        return dict(self.audit[-1]) if self.audit else None

    async def add_seal(self, seal):
        self.seals.append(dict(seal))
        return seal

    async def list_seals(self):
        return [dict(s) for s in self.seals]

    # Usage
    async def log_interaction(self, it):
        _fil(it)
        it.setdefault("created_at", now_iso())
        self.interactions.append({**it, "question": _sceller_texte(it.get("filiale"), (it.get("question") or "")[:2000])})

    async def add_feedback(self, fb):
        fb.setdefault("created_at", now_iso())
        self.feedback.append(fb)

    async def log_connector_call(self, c):
        self.calls.append(_fil({**c, "created_at": now_iso()}))

    async def add_alert(self, a):
        if any(x["source"] == a["source"] and x["reference"] == a["reference"] for x in self.alerts.values()):
            return None
        a = _fil({**a, "statut": "nouvelle", "created_at": now_iso()})
        self.alerts[a["id"]] = a
        return a

    async def update_alert(self, aid, **kw):
        self.alerts[aid].update(kw)
        return self.alerts[aid]

    async def get_alert(self, aid):
        return self.alerts.get(aid)

    async def list_alerts(self, statut=None, limit=200, filiale=None):
        out = [a for a in self.alerts.values() if (not statut or a["statut"] == statut) and _mem_fil(a, filiale)]
        return sorted(out, key=lambda a: a["created_at"], reverse=True)[:limit]

    # Dossiers d'enquête
    async def create_case(self, c):
        c = _fil({"montant_total": 0, "nb_alertes": 0, "antecedents": 0, **_iso(c), "created_at": now_iso(),
                  "updated_at": now_iso()})
        self.cases[c["id"]] = c
        return dict(c)

    async def get_case(self, cid):
        c = self.cases.get(cid)
        return dict(c) if c else None

    async def update_case(self, cid, **kw):
        self.cases[cid].update(_iso(kw), updated_at=now_iso())
        return dict(self.cases[cid])

    async def list_cases(self, statut=None, assigne_a=None, entite=None, limit=200, filiale=None):
        out = [dict(c) for c in self.cases.values() if (not statut or c["statut"] in statut.split(","))
               and (not assigne_a or c.get("assigne_a") == assigne_a) and (not entite or c["entite"] == entite)
               and _mem_fil(c, filiale)]
        return sorted(out, key=lambda c: c["created_at"], reverse=True)[:limit]

    async def add_case_event(self, cid, type_, auteur, contenu=None):
        e = {"id": len(self.case_events) + 1, "case_id": cid, "type": type_, "auteur": auteur,
             "contenu": json.loads(json.dumps(contenu or {}, default=str)), "created_at": now_iso()}
        self.case_events.append(e)
        return e

    async def list_case_events(self, cid):
        return [dict(e) for e in self.case_events if e["case_id"] == cid]

    async def alerts_for_case(self, cid):
        return sorted((dict(a) for a in self.alerts.values() if a.get("case_id") == cid), key=lambda a: a["created_at"])

    async def qualify_case_alerts(self, cid, qualification):
        for a in self.alerts.values():
            if a.get("case_id") == cid:
                a.update(qualification=qualification, statut="close")

    async def qualified_alerts(self, limit=5000):
        return [dict(a) for a in self.alerts.values() if a.get("qualification")][:limit]

    async def audit_rows(self, kind, since, until, filiale=None):
        src = {"interactions": self.interactions, "decisions": list(self.approvals.values()),
               "connecteurs": self.calls, "alertes": list(self.alerts.values())}[kind]
        rows = sorted((r for r in src if since <= r["created_at"][:10] <= until and _mem_fil(r, filiale)),
                      key=lambda r: r["created_at"])
        return [{**r, "question": _ouvrir_texte(r.get("question"))} if kind == "interactions" else r for r in rows]

    async def create_eval_run(self, r):
        self.evals[r["id"]] = {**r, "created_at": now_iso()}

    async def update_eval_run(self, rid, **kw):
        self.evals[rid].update(kw)

    async def list_eval_runs(self, limit=20):
        return sorted(self.evals.values(), key=lambda r: r["created_at"], reverse=True)[:limit]

    async def put_vecteurs(self, lignes):
        self.vecteurs = getattr(self, "vecteurs", {})
        for r in lignes:
            self.vecteurs[r["id"]] = dict(r)

    async def list_vecteurs(self, coll):
        return [dict(r) for r in getattr(self, "vecteurs", {}).values() if r["coll"] == coll]

    async def delete_vecteurs_doc(self, coll, doc_id):
        v = getattr(self, "vecteurs", {})
        for k in [k for k, r in v.items() if r["coll"] == coll and r["doc_id"] == doc_id]:
            v.pop(k)

    async def drop_vecteurs(self, coll):
        v = getattr(self, "vecteurs", {})
        for k in [k for k, r in v.items() if r["coll"] == coll]:
            v.pop(k)

    async def compte_par_filiale(self, siege, days=14):
        """Indicateurs AGRÉGÉS par filiale (vue groupe) : jamais de ligne de donnée, seulement des volumes."""
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        out = {}

        def inc(f, k):
            d = out.setdefault(f or siege, {})
            d[k] = d.get(k, 0) + 1
        for a in self.approvals.values():
            if a.get("status") == "en_attente":
                inc(a.get("filiale"), "decisions_en_attente")
        for a in self.alerts.values():
            if a.get("statut") != "close":
                inc(a.get("filiale"), "alertes_ouvertes")
        for c in self.cases.values():
            if c.get("statut") != "clos":
                inc(c.get("filiale"), "dossiers_ouverts")
        for it in self.interactions:
            if str(it.get("created_at", "")) >= since:
                inc(it.get("filiale"), "interactions")
        return out

    async def sli_counts(self, objs, fenetres):
        """(bons, total) par objectif de service et par fenêtre — même définition que la version SQL."""
        now = datetime.now(timezone.utc)

        def ts(v):
            return v if isinstance(v, datetime) else datetime.fromisoformat(str(v))
        seuil = objs.get("latence_reponses", {}).get("seuil_ms", 15000)
        ev = {
            "reponses_abouties": [(i["created_at"], i.get("status") != "erreur") for i in self.interactions],
            "latence_reponses": [(i["created_at"], (i.get("latency_ms") or 0) <= seuil) for i in self.interactions
                                 if i.get("status") != "erreur"],
            "reponses_verifiees": [(i["created_at"], i.get("status") == "verifie") for i in self.interactions
                                   if i.get("status") in ("verifie", "a_verifier", "non_source")],
            "connecteurs": [(c["created_at"], not c.get("erreur")) for c in self.calls],
            "decisions_delais": [(a["decided_at"], a.get("echeance") is None or ts(a["decided_at"]) <= ts(a["echeance"]))
                                 for a in self.approvals.values() if a.get("decided_at")],
            "ingestion": [(j["updated_at"], j["status"] == "termine") for j in self.jobs.values()
                          if j.get("status") in ("termine", "erreur")],
        }
        out = {}
        for k, rows in ev.items():
            rows = [(ts(t), g) for t, g in rows]
            out[k] = {w: (sum(1 for t, g in rows if g and t > now - timedelta(seconds=s)),
                          sum(1 for t, _ in rows if t > now - timedelta(seconds=s))) for w, s in fenetres.items()}
        return out

    async def connector_stats(self):
        since = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
        return _aggregate_calls([c for c in self.calls if c["created_at"] >= since])

    async def distinct_keys(self, user, seconds):
        since = (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat()
        return {c["cle"] for c in self.calls if c.get("utilisateur") == user and c.get("cle") and c["created_at"] >= since
                and not c.get("erreur")}

    async def usage(self, days=14):
        since = datetime.now(timezone.utc) - timedelta(days=days)
        rows = [i for i in self.interactions if datetime.fromisoformat(i["created_at"]) >= since]
        return _aggregate_usage(rows, self.feedback, days)


def _aggregate_calls(calls):
    """24 h glissantes, et complétude des données comparée aux 7 jours précédents (dérive de schéma à la source)."""
    day = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    out = {}
    for c in calls:
        ts = c["created_at"] if isinstance(c["created_at"], str) else c["created_at"].isoformat()
        a = out.setdefault(c["connecteur"], {"durees": [], "erreurs": 0, "compl": [], "base": []})
        if ts >= day:
            a["durees"].append(c.get("duree_ms") or 0)
            a["erreurs"] += 1 if c.get("erreur") else 0
            if c.get("completude") is not None:
                a["compl"].append(c["completude"])
        elif c.get("completude") is not None:
            a["base"].append(c["completude"])
    res = {}
    for k, v in out.items():
        d = sorted(v["durees"])
        cur = round(sum(v["compl"]) / len(v["compl"]), 3) if v["compl"] else None
        base = round(sum(v["base"]) / len(v["base"]), 3) if v["base"] else None
        res[k] = {"appels_24h": len(d), "erreurs_24h": v["erreurs"],
                  "latence_moyenne_ms": sum(d) // max(len(d), 1), "latence_p95_ms": d[int(0.95 * (len(d) - 1))] if d else 0,
                  "completude_24h": cur, "completude_7j": base,
                  "derive": bool(cur is not None and base is not None and len(v["compl"]) >= 3
                                 and len(v["base"]) >= 3 and base - cur > 0.15)}
    return res


def _aggregate_usage(rows, feedback, days):
    per_day = Counter(r["created_at"][:10] for r in rows)
    today = datetime.now(timezone.utc).date()
    series = [{"jour": (today - timedelta(days=i)).isoformat(),
               "requetes": per_day.get((today - timedelta(days=i)).isoformat(), 0)}
              for i in range(days - 1, -1, -1)]
    per_asst = Counter(r["assistant"] for r in rows)
    lat = [r["latency_ms"] for r in rows if r.get("latency_ms")]
    pos = sum(1 for f in feedback if f["rating"] > 0)
    neg = sum(1 for f in feedback if f["rating"] < 0)
    verif = Counter(r.get("status", "ok") for r in rows)
    return {
        "verification": {k: verif.get(k, 0) for k in ("verifie", "a_verifier", "non_source", "erreur")},
        "total": len(rows),
        "aujourdhui": per_day.get(today.isoformat(), 0),
        "latence_moyenne_ms": int(sum(lat) / len(lat)) if lat else 0,
        "latence_p95_ms": int(sorted(lat)[int(len(lat) * 0.95) - 1]) if lat else 0,
        "satisfaction": round(pos / (pos + neg) * 100) if pos + neg else None,
        "avis": {"positifs": pos, "negatifs": neg},
        "par_jour": series,
        "par_assistant": [{"assistant": k, "requetes": v} for k, v in per_asst.most_common()],
        "utilisateurs": len({r["user_id"] for r in rows}),
    }


# ─────────────────────────────────────────────────────────────────────────────
class PgStore:
    """Stockage PostgreSQL (production). Recherche lexicale plein texte en français."""

    def __init__(self, dsn):
        self.dsn, self.pool = dsn, None

    async def prendre_role_traitement(self):
        """Tente de devenir l'instance de traitement : verrou consultatif de session sur une connexion gardée
        pendant toute la vie du processus (libéré par PostgreSQL si le processus meurt : un autre le reprend)."""
        if getattr(self, "_conn_traitement", None) is None:
            self._conn_traitement = await self.pool.acquire()
        try:
            return bool(await self._conn_traitement.fetchval("SELECT pg_try_advisory_lock($1)", VERROU_TRAITEMENT))
        except Exception:  # connexion perdue (redémarrage ou bascule de PostgreSQL) : nouvelle connexion au tour suivant
            await self._liberer_conn_traitement()
            raise

    async def toujours_elu(self):
        """L'instance de traitement garde-t-elle son verrou ? Le verrou consultatif vit avec la SESSION : connexion
        vivante = verrou tenu ; connexion coupée (redémarrage, bascule CloudNativePG, pg_terminate_backend) = verrou
        perdu, déjà repris peut-être par un autre processus. Sans cette vigie, deux instances scellaient le journal."""
        c = getattr(self, "_conn_traitement", None)
        if c is None:
            return False
        try:
            return bool(await asyncio.wait_for(c.fetchval(
                "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype='advisory' AND granted AND pid=pg_backend_pid()"
                " AND ((classid::bigint << 32) | objid::bigint) = $1)", VERROU_TRAITEMENT), 10))
        except Exception:
            await self._liberer_conn_traitement()
            return False

    async def _liberer_conn_traitement(self):
        c, self._conn_traitement = getattr(self, "_conn_traitement", None), None
        if c is not None:
            try:
                await self.pool.release(c)
            except Exception:
                pass

    async def init(self):
        import asyncpg
        for attempt in range(30):
            try:
                self.pool = await asyncpg.create_pool(self.dsn, min_size=1, max_size=10)
                break
            except Exception:
                if attempt == 29:
                    raise
                await asyncio.sleep(2)
        # Plusieurs processus de SOVRA Core démarrent ensemble (--workers 2, réplicas Kubernetes) : sans verrou, leurs
        # migrations du schéma se bloquaient mutuellement (« deadlock detected », démarrage avorté — constaté lors de
        # la recette tout-en-un 3.25). Un verrou consultatif les fait passer l'une après l'autre ; la seconde ne
        # trouve plus rien à faire (IF NOT EXISTS).
        async with self.pool.acquire() as c:
            async with c.transaction():
                await c.execute("SELECT pg_advisory_xact_lock($1)", VERROU_SCHEMA)
                await c.execute(SCHEMA)

    async def add_document(self, d):
        await self.pool.execute(
            "INSERT INTO core_documents(id,collection,espace,titre,source,mime,chunks,size_bytes,status,created_by,"
            "sha256,version,remplace) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13)",
            d["id"], d["collection"], d["espace"], d.get("titre"), d.get("source"), d.get("mime"),
            d.get("chunks", 0), d.get("size_bytes", 0), d.get("status", "pret"), d.get("created_by"),
            d.get("sha256"), d.get("version", 1), d.get("remplace"))
        await _base_modifiee(self)

    async def update_document(self, doc_id, **kw):
        sets = ", ".join(f"{k}=${i + 2}" for i, k in enumerate(kw))
        await self.pool.execute(f"UPDATE core_documents SET {sets} WHERE id=$1", doc_id, *kw.values())
        if "status" in kw:
            await _base_modifiee(self)

    async def list_documents(self, collection=None):
        rows = await self.pool.fetch(
            "SELECT * FROM core_documents WHERE ($1::text IS NULL OR collection=$1) ORDER BY created_at DESC",
            collection)
        return [_row(r) for r in rows]

    async def delete_document(self, doc_id):
        rows = await self.pool.fetch("SELECT id FROM core_chunks WHERE doc_id=$1", doc_id)
        await self.pool.execute("DELETE FROM core_documents WHERE id=$1", doc_id)
        await _base_modifiee(self)
        return [r["id"] for r in rows]

    async def put_original(self, sha, data, octets=None, compresse=False, stockage="base", octets_stockes=None):
        await self.pool.execute(
            "INSERT INTO core_originaux(sha256,contenu,octets,compresse,stockage,octets_stockes) VALUES($1,$2,$3,$4,$5,$6)"
            " ON CONFLICT DO NOTHING", sha, bytes(data), octets if octets is not None else len(data), compresse, stockage,
            octets_stockes if octets_stockes is not None else len(data))

    async def get_original(self, sha):
        r = await self.pool.fetchrow("SELECT contenu FROM core_originaux WHERE sha256=$1", sha)
        return bytes(r["contenu"]) if r else None

    async def get_original_meta(self, sha):
        r = await self.pool.fetchrow("SELECT octets, compresse, stockage, octets_stockes FROM core_originaux WHERE sha256=$1",
                                     sha)
        return {"octets": r["octets"], "compresse": bool(r["compresse"]), "stockage": r["stockage"] or "base",
                "octets_stockes": r["octets_stockes"] or r["octets"]} if r else None

    async def delete_original(self, sha):
        await self.pool.execute("DELETE FROM core_originaux WHERE sha256=$1", sha)

    async def originals_stats(self):
        r = await self.pool.fetchrow("SELECT count(*) AS n, coalesce(sum(octets),0) AS o, "
                                     "coalesce(sum(coalesce(octets_stockes, octets)),0) AS s, "
                                     "coalesce(sum(coalesce(octets_stockes, octets)) FILTER (WHERE coalesce(stockage,'base')"
                                     " = 'base'),0) AS b FROM core_originaux")
        return {"nombre": r["n"], "octets": int(r["o"]), "octets_stockes": int(r["s"]), "octets_en_base": int(r["b"])}

    async def list_originals(self, stockage, limit=1000):
        return [r["sha256"] for r in await self.pool.fetch(
            "SELECT sha256 FROM core_originaux WHERE coalesce(stockage,'base')=$1 ORDER BY sha256 LIMIT $2", stockage, limit)]

    async def mark_original_moved(self, sha, stockage):
        await self.pool.execute("UPDATE core_originaux SET stockage=$2, contenu=''::bytea WHERE sha256=$1", sha, stockage)

    async def chunks_of(self, doc_id):
        from .coffre import ouvrir_passage
        return [ouvrir_passage(_row(r)) for r in await self.pool.fetch(
            "SELECT id,doc_id,collection,espace,section,titre,ord,text FROM core_chunks WHERE doc_id=$1 ORDER BY ord",
            doc_id)]

    async def retire_chunks(self, doc_id):
        await self.pool.execute("DELETE FROM core_chunks WHERE doc_id=$1", doc_id)

    async def add_chunks(self, chunks):
        await self.pool.executemany(
            "INSERT INTO core_chunks(id,doc_id,collection,espace,section,titre,ord,text,jetons) "
            "VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9) ON CONFLICT (id) DO UPDATE SET text=EXCLUDED.text, jetons=EXCLUDED.jetons",
            [(c["id"], c["doc_id"], c["collection"], c["espace"], c.get("section"), c.get("titre"),
              c.get("ord", 0), c["text"], j) for c, j in _proteger_passages(chunks)])

    async def lexical_search(self, collection, query, limit=30, espaces=None):
        rows = await self.pool.fetch(
            """WITH q AS (SELECT replace(websearch_to_tsquery('french', $1)::text, ' & ', ' | ')::tsquery AS q)
               SELECT c.id, ts_rank_cd(c.tsv, q.q, 32) AS score, c.doc_id, c.collection, c.espace,
                      c.section, c.titre, c.ord, c.text
               FROM core_chunks c JOIN core_documents d ON d.id = c.doc_id AND d.status = 'pret', q
               WHERE q.q::text <> '' AND c.collection=$2 AND c.tsv @@ q.q
                 AND ($3::text[] IS NULL OR c.espace = ANY($3)) AND c.jetons IS NULL
               ORDER BY score DESC LIMIT $4""", query, collection, espaces or None, limit)
        out = [(r["id"], float(r["score"]), {k: r[k] for k in r.keys() if k != "score"}) for r in rows]
        from . import groupe
        for f, jq in _requetes_aveugles(query, espaces).items():  # passages chiffrés : index aveugle de la filiale
            esp_f = [e for e in espaces if groupe.proprietaire(e) == f]
            for r in await self.pool.fetch(
                    """SELECT c.id, (SELECT count(*) FROM unnest(c.jetons) j WHERE j = ANY($1))::float
                              / (1 + cardinality(c.jetons) / 180.0) AS score,
                              c.doc_id, c.collection, c.espace, c.section, c.titre, c.ord, c.text
                       FROM core_chunks c JOIN core_documents d ON d.id = c.doc_id AND d.status = 'pret'
                       WHERE c.jetons && $1 AND c.collection = $2 AND c.espace = ANY($3)
                       ORDER BY score DESC LIMIT $4""", jq, collection, esp_f, limit * 5):
                out.append((r["id"], float(r["score"]), {**{k: r[k] for k in r.keys() if k != "score"}, "_aveugle": True}))
        return _ouvrir_et_verifier(query, out, limit)

    async def collections(self):
        rows = await self.pool.fetch(
            "SELECT collection AS name, count(*) AS documents, coalesce(sum(chunks),0) AS chunks,"
            " array_agg(DISTINCT espace) AS espaces FROM core_documents WHERE status='pret' GROUP BY collection ORDER BY 1")
        return [dict(r) for r in rows]

    async def create_job(self, j):
        await self.pool.execute(
            "INSERT INTO core_jobs(id,filename,collection,espace,status,progress,message,created_by)"
            " VALUES($1,$2,$3,$4,$5,$6,$7,$8)", j["id"], j["filename"], j["collection"], j["espace"],
            j["status"], j.get("progress", 0), j.get("message", ""), j.get("created_by"))

    async def update_job(self, job_id, **kw):
        sets = ", ".join(f"{k}=${i + 2}" for i, k in enumerate(kw))
        await self.pool.execute(f"UPDATE core_jobs SET {sets}, updated_at=now() WHERE id=$1", job_id, *kw.values())

    async def list_jobs(self, limit=30):
        return [_row(r) for r in await self.pool.fetch(
            "SELECT * FROM core_jobs ORDER BY created_at DESC LIMIT $1", limit)]

    async def create_approval(self, a):
        _fil(a)
        _demandeur(a)
        await self.pool.execute(
            "INSERT INTO core_approvals(id,kind,title,summary,payload,risk,status,requested_by,assistant,filiale,"
            "requested_by_id) VALUES($1,$2,$3,$4,$5::jsonb,$6,'en_attente',$7,$8,$9,$10)", a["id"], a["kind"],
            a["title"], a.get("summary"), json.dumps(a.get("payload", {})), a.get("risk", "modere"),
            a.get("requested_by"), a.get("assistant"), a.get("filiale"), a.get("requested_by_id"))
        return await self.get_approval(a["id"])

    async def put_object(self, kind, oid, data, owner=None):
        data = _sceller(kind, data)
        await self.pool.execute(
            "INSERT INTO core_objects(kind,id,data,owner) VALUES($1,$2,$3::jsonb,$4) ON CONFLICT (kind,id) "
            "DO UPDATE SET data=EXCLUDED.data, updated_at=now()", kind, oid, json.dumps(data, default=str), owner)
        return await self.get_object(kind, oid)

    @staticmethod
    def _obj(r):
        d = _row(r)
        return _ouvrir({**json.loads(d.pop("data")), **{k: d[k] for k in ("id", "owner", "created_at", "updated_at")}})

    async def get_object(self, kind, oid):
        r = await self.pool.fetchrow("SELECT * FROM core_objects WHERE kind=$1 AND id=$2", kind, oid)
        return self._obj(r) if r else None

    async def list_objects(self, kind, limit=100, owner=None):
        return [self._obj(r) for r in await self.pool.fetch(
            "SELECT * FROM core_objects WHERE kind=$1 AND ($3::text IS NULL OR owner=$3) "
            "ORDER BY updated_at DESC LIMIT $2", kind, limit, owner)]

    async def delete_object(self, kind, oid):
        return (await self.pool.execute("DELETE FROM core_objects WHERE kind=$1 AND id=$2", kind, oid)) != "DELETE 0"

    async def create_object_if_absent(self, kind, oid, data):
        """Création atomique : False si l'objet existe déjà (jamais écrasé)."""
        data = _sceller(kind, data)
        r = await self.pool.execute("INSERT INTO core_objects(kind,id,data) VALUES($1,$2,$3::jsonb) "
                                    "ON CONFLICT (kind,id) DO NOTHING", kind, oid, json.dumps(data, default=str))
        return r == "INSERT 0 1"

    async def list_objects_filtre(self, kind, statuts=None, egal=None, au_plus=None):
        """Objets SANS limite de nombre, filtrés côté base sur des champs en clair (noms de champs contrôlés)."""
        cond, args = ["kind=$1"], [kind]
        champ = re.compile(r"^[a-z_]{1,40}$")
        if statuts:
            args.append(list(statuts))
            cond.append(f"data->>'statut' = ANY(${len(args)}::text[])")
        for c, v in (egal or {}).items():
            if not champ.match(c):
                raise ValueError("champ de filtre invalide")
            args.append(str(v))
            cond.append(f"data->>'{c}' = ${len(args)}")
        if au_plus:
            if not champ.match(au_plus[0]):
                raise ValueError("champ de filtre invalide")
            args.append(str(au_plus[1]))
            cond.append(f"data->>'{au_plus[0]}' <= ${len(args)}")
        return [self._obj(r) for r in await self.pool.fetch(
            "SELECT * FROM core_objects WHERE " + " AND ".join(cond), *args)]

    async def put_object_si_bail(self, kind, oid, data, instance):
        """Écriture CONDITIONNELLE et atomique : seulement si le bail appartient toujours à « instance »."""
        data = _sceller(kind, data)
        r = await self.pool.execute(
            "UPDATE core_objects SET data=$3::jsonb, updated_at=now() WHERE kind=$1 AND id=$2 "
            "AND data->'bail'->>'instance' = $4", kind, oid, json.dumps(data, default=str), instance)
        return await self.get_object(kind, oid) if r == "UPDATE 1" else None

    async def claim_object(self, kind, oid, instance, ttl_s, statut="en_cours"):
        """Bail exclusif, atomique : une seule instance exécute une mission (ou un envoi) donné."""
        r = await self.pool.execute(
            "UPDATE core_objects SET data = jsonb_set(data, '{bail}', jsonb_build_object('instance', $3::text, "
            "'expire', $4::text)), updated_at = now() "
            "WHERE kind=$1 AND id=$2 AND data->>'statut' = $5 AND (data->'bail' IS NULL "
            "OR jsonb_typeof(data->'bail') = 'null' OR data->'bail'->>'instance' = $3 "
            "OR (data->'bail'->>'expire')::timestamptz < now())", kind, oid, instance, _plus(ttl_s), statut)
        return r == "UPDATE 1"

    async def purge_objects(self, kind, before_iso):
        r = await self.pool.execute("DELETE FROM core_objects WHERE kind=$1 AND updated_at < $2",
                                    kind, datetime.fromisoformat(before_iso))
        return int(r.split()[-1])

    async def list_approvals(self, status=None, filiale=None, limit=None):
        """Sans limite par défaut (LIMIT NULL) : l'escalade et les indicateurs voient TOUTES les demandes."""
        return [_row(r) for r in await self.pool.fetch(
            "SELECT * FROM core_approvals WHERE ($1::text IS NULL OR status=$1) "
            "AND ($2::text IS NULL OR coalesce(filiale, $3)=$2) ORDER BY created_at DESC LIMIT $4",
            status, filiale, _sql_fil(), limit)]

    async def get_approval(self, aid):
        r = await self.pool.fetchrow("SELECT * FROM core_approvals WHERE id=$1", aid)
        return _row(r) if r else None

    async def decide_approval(self, aid, status, user, comment):
        await self.pool.execute(
            "UPDATE core_approvals SET status=$2, decided_by=$3, decided_at=now(), comment=$4 WHERE id=$1",
            aid, status, user, comment)
        return await self.get_approval(aid)

    async def decide_approval_if(self, aid, expected_signatures, status, user, comment):
        r = await self.pool.fetchrow(
            "UPDATE core_approvals SET status=$3, decided_by=$4, decided_at=now(), comment=$5 WHERE id=$1 AND "
            "status='en_attente' AND signatures IS NOT DISTINCT FROM $2::jsonb RETURNING *", aid,
            None if expected_signatures is None else json.dumps(expected_signatures, ensure_ascii=False),
            status, user, comment)
        return _row(r) if r else None

    async def update_approval_if(self, aid, expected_signatures, **kw):
        cols, vals = [], []
        for k, v in kw.items():
            cols.append(f"{k}=${len(vals) + 3}" + ("::jsonb" if k == "signatures" else ""))
            vals.append(json.dumps(v, ensure_ascii=False, default=str) if k == "signatures" else v)
        r = await self.pool.fetchrow(
            f"UPDATE core_approvals SET {', '.join(cols)} WHERE id=$1 AND status='en_attente' AND "
            "signatures IS NOT DISTINCT FROM $2::jsonb RETURNING *", aid,
            None if expected_signatures is None else json.dumps(expected_signatures, ensure_ascii=False), *vals)
        return _row(r) if r else None

    async def add_approval_event(self, aid, type_, auteur, contenu=None):
        r = await self.pool.fetchrow(
            "INSERT INTO core_approval_events(approval_id,type,auteur,contenu) VALUES($1,$2,$3,$4::jsonb) RETURNING *",
            aid, type_, auteur, json.dumps(contenu or {}, ensure_ascii=False, default=str))
        return _event(r)

    async def list_approval_events(self, aid):
        return [_event(r) for r in await self.pool.fetch(
            "SELECT * FROM core_approval_events WHERE approval_id=$1 ORDER BY id", aid)]

    async def append_audit(self, build, filiale=None):
        # Verrou transactionnel : une seule écriture à la fois, même avec plusieurs instances de SOVRA Core
        async with self.pool.acquire() as c, c.transaction():
            await c.execute("SELECT pg_advisory_xact_lock(hashtext('sovra_audit'))")
            last = await c.fetchrow("SELECT seq, hash FROM core_audit ORDER BY seq DESC LIMIT 1")
            if filiale:
                lf = await c.fetchrow("SELECT fil_seq, hash FROM core_audit WHERE filiale=$1 AND fil_seq IS NOT NULL "
                                      "ORDER BY seq DESC LIMIT 1", filiale)
                e = build((last["seq"] if last else 0) + 1, last["hash"] if last else None,
                          (lf["fil_seq"] if lf else 0) + 1, lf["hash"] if lf else None)
            else:
                e = build((last["seq"] if last else 0) + 1, last["hash"] if last else None)
            await c.execute("INSERT INTO core_audit(seq,ts,type,acteur,objet,canon,hash,filiale,fil_seq) "
                            "VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9)", e["seq"], e["ts"], e["type"], e["acteur"], e["objet"],
                            e["canon"], e["hash"], filiale, e.get("fil_seq"))
            return e

    async def audit_tetes_filiales(self):
        return {r["filiale"]: {"fil_seq": r["fil_seq"], "hash": r["hash"]} for r in await self.pool.fetch(
            "SELECT DISTINCT ON (filiale) filiale, fil_seq, hash FROM core_audit WHERE fil_seq IS NOT NULL "
            "ORDER BY filiale, seq DESC")}

    async def add_seal_filiale(self, s):
        await self.pool.execute("INSERT INTO core_audit_seals_filiales(filiale,fil_seq,hash,ts,cle,signature) "
                                "VALUES($1,$2,$3,$4,$5,$6) ON CONFLICT DO NOTHING", s["filiale"], s["fil_seq"], s["hash"],
                                s["ts"], s["cle"], s["signature"])
        return s

    async def list_seals_filiales(self, filiale=None):
        return [dict(r) for r in await self.pool.fetch(
            "SELECT * FROM core_audit_seals_filiales WHERE ($1::text IS NULL OR filiale=$1) ORDER BY filiale, fil_seq",
            filiale)]

    async def list_audit(self, after_seq=0, limit=5000, objet=None, type_=None):
        return [dict(r) for r in await self.pool.fetch(
            "SELECT * FROM core_audit WHERE seq > $1 AND ($3::text IS NULL OR objet=$3) AND ($4::text IS NULL OR type=$4) "
            "ORDER BY seq LIMIT $2", after_seq, limit, objet, type_)]

    async def audit_head(self):
        r = await self.pool.fetchrow("SELECT * FROM core_audit ORDER BY seq DESC LIMIT 1")
        return dict(r) if r else None

    async def add_seal(self, seal):
        await self.pool.execute("INSERT INTO core_audit_seals(seq,hash,ts,cle,signature) VALUES($1,$2,$3,$4,$5) "
                                "ON CONFLICT DO NOTHING", seal["seq"], seal["hash"], seal["ts"], seal["cle"], seal["signature"])
        return seal

    async def list_seals(self):
        return [dict(r) for r in await self.pool.fetch("SELECT * FROM core_audit_seals ORDER BY seq")]

    async def log_interaction(self, it):
        _fil(it)
        await self.pool.execute(
            "INSERT INTO core_interactions(id,user_id,assistant,question,latency_ms,sources,tools,status,filiale)"
            " VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9)", it["id"], it["user_id"], it["assistant"],
            _sceller_texte(it.get("filiale"), (it.get("question") or "")[:2000]),
            it.get("latency_ms"), it.get("sources", 0), it.get("tools", 0), it.get("status", "ok"), it.get("filiale"))

    async def add_feedback(self, fb):
        await self.pool.execute(
            "INSERT INTO core_feedback(interaction_id,rating,comment,user_id) VALUES($1,$2,$3,$4)",
            fb["interaction_id"], fb["rating"], fb.get("comment"), fb.get("user_id"))

    async def add_alert(self, a):
        a = _fil(dict(a))
        r = await self.pool.fetchrow(
            "INSERT INTO core_alerts(id,source,reference,score,niveau,motifs,details,filiale) VALUES($1,$2,$3,$4,$5,"
            "$6::jsonb,$7::jsonb,$8) ON CONFLICT (source, reference) DO NOTHING RETURNING *", a["id"], a["source"],
            a["reference"], a["score"], a["niveau"], json.dumps(a["motifs"], ensure_ascii=False),
            json.dumps(a.get("details", {}), ensure_ascii=False, default=str), a.get("filiale"))
        return _alert(r) if r else None

    async def update_alert(self, aid, **kw):
        sets = ", ".join(f"{k}=${i + 2}" for i, k in enumerate(kw))
        return _alert(await self.pool.fetchrow(f"UPDATE core_alerts SET {sets} WHERE id=$1 RETURNING *", aid, *kw.values()))

    async def get_alert(self, aid):
        r = await self.pool.fetchrow("SELECT * FROM core_alerts WHERE id=$1", aid)
        return _alert(r) if r else None

    async def list_alerts(self, statut=None, limit=200, filiale=None):
        return [_alert(r) for r in await self.pool.fetch(
            "SELECT * FROM core_alerts WHERE ($1::text IS NULL OR statut=$1) "
            "AND ($3::text IS NULL OR coalesce(filiale, $4)=$3) ORDER BY created_at DESC LIMIT $2",
            statut, limit, filiale, _sql_fil())]

    # Dossiers d'enquête
    async def create_case(self, c):
        c = _fil(dict(c))
        cols = [k for k in c if k not in ("created_at", "updated_at")]
        await self.pool.execute(
            f"INSERT INTO core_cases({','.join(cols)}) VALUES({','.join(f'${i + 1}' for i in range(len(cols)))})",
            *[c[k] for k in cols])
        return await self.get_case(c["id"])

    async def get_case(self, cid):
        r = await self.pool.fetchrow("SELECT * FROM core_cases WHERE id=$1", cid)
        return _row(r) if r else None

    async def update_case(self, cid, **kw):
        sets = ", ".join(f"{k}=${i + 2}" for i, k in enumerate(kw))
        return _row(await self.pool.fetchrow(
            f"UPDATE core_cases SET {sets}, updated_at=now() WHERE id=$1 RETURNING *", cid, *kw.values()))

    async def list_cases(self, statut=None, assigne_a=None, entite=None, limit=200, filiale=None):
        return [_row(r) for r in await self.pool.fetch(
            "SELECT * FROM core_cases WHERE ($1::text IS NULL OR statut = ANY(string_to_array($1, ','))) "
            "AND ($2::text IS NULL OR assigne_a=$2) AND ($3::text IS NULL OR entite=$3) "
            "AND ($5::text IS NULL OR coalesce(filiale, $6)=$5) "
            "ORDER BY created_at DESC LIMIT $4", statut, assigne_a, entite, limit, filiale, _sql_fil())]

    async def add_case_event(self, cid, type_, auteur, contenu=None):
        r = await self.pool.fetchrow(
            "INSERT INTO core_case_events(case_id,type,auteur,contenu) VALUES($1,$2,$3,$4::jsonb) RETURNING *",
            cid, type_, auteur, json.dumps(contenu or {}, ensure_ascii=False, default=str))
        return _event(r)

    async def list_case_events(self, cid):
        return [_event(r) for r in await self.pool.fetch(
            "SELECT * FROM core_case_events WHERE case_id=$1 ORDER BY id", cid)]

    async def alerts_for_case(self, cid):
        return [_alert(r) for r in await self.pool.fetch(
            "SELECT * FROM core_alerts WHERE case_id=$1 ORDER BY created_at", cid)]

    async def qualify_case_alerts(self, cid, qualification):
        await self.pool.execute("UPDATE core_alerts SET qualification=$2, statut='close' WHERE case_id=$1",
                                cid, qualification)

    async def qualified_alerts(self, limit=5000):
        return [_alert(r) for r in await self.pool.fetch(
            "SELECT * FROM core_alerts WHERE qualification IS NOT NULL ORDER BY created_at DESC LIMIT $1", limit)]

    async def audit_rows(self, kind, since, until, filiale=None):
        table = {"interactions": "core_interactions", "decisions": "core_approvals",
                 "connecteurs": "core_connector_calls", "alertes": "core_alerts"}[kind]
        rows = await self.pool.fetch(
            f"SELECT * FROM {table} WHERE created_at::date BETWEEN $1::text::date AND $2::text::date"
            " AND ($3::text IS NULL OR coalesce(filiale,$4) = $3) ORDER BY created_at", since, until, filiale, _sql_fil())
        out = [_alert(r) if kind == "alertes" else _row(r) for r in rows]
        return [{**r, "question": _ouvrir_texte(r.get("question"))} if kind == "interactions" else r for r in out]

    async def put_vecteurs(self, lignes):
        await self.pool.executemany(
            "INSERT INTO core_vecteurs(id,coll,filiale,espace,doc_id,donnees) VALUES($1,$2,$3,$4,$5,$6) "
            "ON CONFLICT (id) DO UPDATE SET coll=EXCLUDED.coll, donnees=EXCLUDED.donnees, espace=EXCLUDED.espace",
            [(r["id"], r["coll"], r["filiale"], r["espace"], r["doc_id"], r["donnees"]) for r in lignes])

    async def list_vecteurs(self, coll):
        return [dict(r) for r in await self.pool.fetch("SELECT * FROM core_vecteurs WHERE coll=$1", coll)]

    async def delete_vecteurs_doc(self, coll, doc_id):
        await self.pool.execute("DELETE FROM core_vecteurs WHERE coll=$1 AND doc_id=$2", coll, doc_id)

    async def drop_vecteurs(self, coll):
        await self.pool.execute("DELETE FROM core_vecteurs WHERE coll=$1", coll)

    async def compte_par_filiale(self, siege, days=14):
        out = {}
        for k, q in (("decisions_en_attente", "SELECT coalesce(filiale,$1) f, count(*) n FROM core_approvals "
                                              "WHERE status='en_attente' GROUP BY 1"),
                     ("alertes_ouvertes", "SELECT coalesce(filiale,$1) f, count(*) n FROM core_alerts "
                                          "WHERE statut<>'close' GROUP BY 1"),
                     ("dossiers_ouverts", "SELECT coalesce(filiale,$1) f, count(*) n FROM core_cases "
                                          "WHERE statut<>'clos' GROUP BY 1")):
            for r in await self.pool.fetch(q, siege):
                out.setdefault(r["f"], {})[k] = r["n"]
        for r in await self.pool.fetch(
                "SELECT coalesce(filiale,$1) f, count(*) n FROM core_interactions "
                "WHERE created_at > now() - make_interval(days => $2) GROUP BY 1", siege, days):
            out.setdefault(r["f"], {})["interactions"] = r["n"]
        return out

    async def create_eval_run(self, r):
        await self.pool.execute("INSERT INTO core_eval_runs(id,statut,progression,total) VALUES($1,$2,0,0)",
                                r["id"], r["statut"])

    async def update_eval_run(self, rid, **kw):
        if "resultats" in kw:
            kw["resultats"] = json.dumps(kw["resultats"], ensure_ascii=False)
        sets = ", ".join(f"{k}=${i + 2}" + ("::jsonb" if k == "resultats" else "") for i, k in enumerate(kw))
        await self.pool.execute(f"UPDATE core_eval_runs SET {sets} WHERE id=$1", rid, *kw.values())

    async def list_eval_runs(self, limit=20):
        rows = [_row(r) for r in await self.pool.fetch(
            "SELECT * FROM core_eval_runs ORDER BY created_at DESC LIMIT $1", limit)]
        for r in rows:
            if isinstance(r.get("resultats"), str):
                r["resultats"] = json.loads(r["resultats"])
        return rows

    async def log_connector_call(self, c):
        c = _fil(dict(c))
        await self.pool.execute(
            "INSERT INTO core_connector_calls(connecteur,operation,utilisateur,duree_ms,lignes,erreur,completude,cle,"
            "filiale) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9)", c["connecteur"], c["operation"], c.get("utilisateur"),
            c["duree_ms"], c["lignes"], c.get("erreur"), c.get("completude"), c.get("cle"), c.get("filiale"))

    async def connector_stats(self):
        rows = await self.pool.fetch("SELECT connecteur, duree_ms, erreur, completude, created_at FROM core_connector_calls"
                                     " WHERE created_at > now() - interval '8 days'")
        return _aggregate_calls([dict(r) for r in rows])

    async def sli_counts(self, objs, fenetres):
        seuil = int(objs.get("latence_reponses", {}).get("seuil_ms", 15000))
        specs = {  # (table, horodatage, périmètre, « bon »)
            "reponses_abouties": ("core_interactions", "created_at", "TRUE", "status <> 'erreur'"),
            "latence_reponses": ("core_interactions", "created_at", "status <> 'erreur'", f"coalesce(latency_ms,0) <= {seuil}"),
            "reponses_verifiees": ("core_interactions", "created_at", "status IN ('verifie','a_verifier','non_source')",
                                   "status = 'verifie'"),
            "connecteurs": ("core_connector_calls", "created_at", "TRUE", "erreur IS NULL"),
            "decisions_delais": ("core_approvals", "decided_at", "decided_at IS NOT NULL",
                                 "echeance IS NULL OR decided_at <= echeance"),
            "ingestion": ("core_jobs", "updated_at", "status IN ('termine','erreur')", "status = 'termine'"),
        }
        out = {}
        for k, (table, ts, scope, good) in specs.items():
            cols = ", ".join(f"count(*) FILTER (WHERE {ts} > now() - interval '{s} seconds' AND ({good})) AS b_{w}, "
                             f"count(*) FILTER (WHERE {ts} > now() - interval '{s} seconds') AS t_{w}"
                             for w, s in fenetres.items())
            r = await self.pool.fetchrow(f"SELECT {cols} FROM {table} WHERE ({scope}) AND {ts} > now() - interval "
                                         f"'{max(fenetres.values())} seconds'")
            out[k] = {w: (r[f"b_{w}"], r[f"t_{w}"]) for w in fenetres}
        return out

    async def distinct_keys(self, user, seconds):
        rows = await self.pool.fetch(
            "SELECT DISTINCT cle FROM core_connector_calls WHERE utilisateur=$1 AND cle IS NOT NULL AND erreur IS NULL"
            " AND created_at > now() - make_interval(secs => $2)", user, float(seconds))
        return {r["cle"] for r in rows}

    async def usage(self, days=14):
        rows = [_row(r) for r in await self.pool.fetch(
            "SELECT user_id, assistant, latency_ms, status, created_at FROM core_interactions"
            " WHERE created_at > now() - make_interval(days => $1)", days)]
        fb = [_row(r) for r in await self.pool.fetch(
            "SELECT rating FROM core_feedback WHERE created_at > now() - make_interval(days => $1)", days)]
        return _aggregate_usage(rows, fb, days)


def _event(r):
    d = _row(r)
    if isinstance(d.get("contenu"), str):
        d["contenu"] = json.loads(d["contenu"])
    return d


def _alert(r):
    d = _row(r)
    for k in ("motifs", "details"):
        if isinstance(d.get(k), str):
            d[k] = json.loads(d[k])
    return d


def make_store():
    if settings.DEMO or not settings.DATABASE_URL:
        return MemStore()
    return PgStore(settings.DATABASE_URL)
