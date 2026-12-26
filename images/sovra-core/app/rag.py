"""SOVRA Core · CODEX — ingestion documentaire et recherche hybride (dense + lexicale + reranking)."""
import asyncio
import hashlib
import json
import html
import re
import uuid
from pathlib import Path

import httpx

from . import audit, groupe, injection, notifications, settings
from .store import new_id

# ─────────────────────────────────────────────────────────────────────────────
#  Index vectoriel
# ─────────────────────────────────────────────────────────────────────────────


class QdrantIndex:
    def __init__(self):
        self.http = httpx.AsyncClient(base_url=settings.QDRANT_URL, timeout=120,
                                      headers={"api-key": settings.QDRANT_API_KEY})
        self.known = set()

    async def ensure(self, coll, dim):
        if coll in self.known:
            return
        r = await self.http.get(f"/collections/{coll}")
        if r.status_code != 200:
            r = await self.http.put(f"/collections/{coll}", json={
                "vectors": {"size": dim, "distance": "Cosine"},
                "replication_factor": settings.QDRANT_REPLICATION,
                "optimizers_config": {"default_segment_number": 2}})
            r.raise_for_status()
            for f in ("espace", "doc_id"):
                await self.http.put(f"/collections/{coll}/index",
                                    json={"field_name": f, "field_schema": "keyword"})
        self.known.add(coll)

    async def upsert(self, coll, points):
        points = proteger_points(points)  # passages d'une filiale : chiffrés aussi dans l'index vectoriel
        await self.ensure(coll, len(points[0]["vector"]))
        for i in range(0, len(points), 128):
            r = await self.http.put(f"/collections/{coll}/points?wait=true", json={"points": points[i:i + 128]})
            r.raise_for_status()

    async def search(self, coll, vector, limit=30, espaces=None):
        body = {"vector": vector, "limit": limit, "with_payload": True}
        if espaces:
            body["filter"] = {"must": [{"key": "espace", "match": {"any": list(espaces)}}]}
        r = await self.http.post(f"/collections/{coll}/points/search", json=body)
        if r.status_code == 404:
            return []
        r.raise_for_status()
        return [(h["id"], float(h["score"]), ouvrir_passage(h["payload"])) for h in r.json()["result"]]

    async def drop(self, coll):
        await self.http.delete(f"/collections/{coll}")
        self.known.discard(coll)

    async def delete_doc(self, coll, doc_id):
        await self.http.post(f"/collections/{coll}/points/delete?wait=true",
                             json={"filter": {"must": [{"key": "doc_id", "match": {"value": doc_id}}]}})


def proteger_points(points):
    from .coffre import proteger_passage
    if not groupe.actif():
        return points
    return [{**p, "payload": proteger_passage(p["payload"], groupe.proprietaire(p["payload"].get("espace", "")))[0]}
            if "text" in (p.get("payload") or {}) else p for p in points]


def ouvrir_passage(p):
    from .coffre import ouvrir_passage as o
    return o(p)


def _fwht(a):
    """Transformée de Walsh-Hadamard rapide sur les lignes de a (n, D), D puissance de 2 — O(D log D)."""
    import numpy as np
    n, d = a.shape
    h = 1
    while h < d:
        a = a.reshape(n, d // (2 * h), 2, h)
        a = np.concatenate((a[:, :, :1, :] + a[:, :, 1:, :], a[:, :, :1, :] - a[:, :, 1:, :]), axis=2)
        h *= 2
    return a.reshape(n, d)


def rotation(graine, x):
    """Rotation orthogonale SECRÈTE (3 tours signes aléatoires + permutation + Hadamard), dérivée de la graine de
    la filiale. Les produits scalaires sont conservés (la recherche est identique), mais un vecteur tourné ne
    ressemble plus à un vecteur du modèle : les méthodes qui reconstituent un texte à partir de son vecteur
    supposent l'espace d'origine. x : (n, d) → (n, D), D = puissance de 2 ≥ d."""
    import numpy as np
    x = np.atleast_2d(np.asarray(x, dtype=np.float32))
    n, d = x.shape
    D = 1 << max(0, (d - 1).bit_length())
    if D != d:
        x = np.hstack([x, np.zeros((n, D - d), dtype=np.float32)])
    rng = np.random.default_rng(int.from_bytes(hashlib.sha256(graine + D.to_bytes(4, "big")).digest(), "big"))
    for _ in range(3):
        signes = rng.choice(np.array([-1.0, 1.0], dtype=np.float32), D)
        perm = rng.permutation(D)
        x = _fwht(x[:, perm] * signes) / np.float32(np.sqrt(D))
    return x


def _memoire_hors_vidage(nbytes):
    """Tampon exclu des vidages mémoire (MADV_DONTDUMP) et, si permis, verrouillé hors du swap (mlock)."""
    import mmap
    m = mmap.mmap(-1, max(nbytes, 1))
    for a in ("MADV_DONTDUMP",):
        if hasattr(mmap, a):
            try:
                m.madvise(getattr(mmap, a))
            except OSError:
                pass
    try:
        import ctypes
        buf = (ctypes.c_char * len(m)).from_buffer(m)
        ctypes.CDLL(None).mlock(ctypes.addressof(buf), ctypes.c_size_t(len(m)))
        del buf
    except Exception:
        pass
    return m


class IndexProtege:
    """Vecteurs des documents d'une filiale (groupe, clé de filiale) : JAMAIS dans l'index vectoriel partagé.

      • en base : vecteur + métadonnées chiffrés avec la clé de la filiale (table core_vecteurs) ;
      • en mémoire de SOVRA Core : vecteurs TOURNÉS par une rotation secrète propre à la filiale (graine obtenue
        du coffre à chaque indexation et à chaque recherche, jamais conservée), dans un tampon exclu des vidages
        mémoire ; texte des passages gardé CHIFFRÉ, déchiffré en un lot pour les seuls résultats ;
      • option par filiale « vecteurs: aucun » : pas de recherche sémantique pour ses documents (lexicale seule),
        donc aucun vecteur nulle part.
    Les autres espaces (régulateur, groupe, banque sans groupe) restent dans l'index vectoriel habituel."""

    def __init__(self, base, store):
        self.base, self.store = base, store
        self.mem = {}  # collection → filiale → {"ids", "esp", "doc", "pay", "mat", "tampon"}

    def __getattr__(self, k):
        return getattr(self.base, k)

    @staticmethod
    def _proprietaire(p):
        from .coffre import COFFRE
        if not groupe.actif():
            return None
        f = groupe.proprietaire((p.get("payload") or {}).get("espace", ""))
        return f if f and COFFRE.actif(f) else None

    @staticmethod
    def _sans_vecteurs(f):
        return ((groupe.config().get("filiales") or {}).get(f) or {}).get("vecteurs") == "aucun"

    @staticmethod
    def _graine(f):
        from .coffre import COFFRE
        return COFFRE.graine_rotation(f) if settings.VECTEURS_ROTATION else None

    @staticmethod
    def _figer(sous, mat):
        """Range la matrice dans un tampon hors vidage mémoire."""
        import numpy as np
        mat = np.ascontiguousarray(mat, dtype=np.float32)
        t = _memoire_hors_vidage(mat.nbytes)
        a = np.frombuffer(t, dtype=np.float32, count=mat.size).reshape(mat.shape) if mat.size else mat
        if mat.size:
            a[:] = mat
        sous["mat"], sous["tampon"] = a, t

    async def _charger(self, coll):
        import numpy as np
        from .coffre import COFFRE
        if coll in self.mem:
            return self.mem[coll]
        lignes = await self.store.list_vecteurs(coll)
        clairs = COFFRE.dechiffrer_lot([r["donnees"] for r in lignes])
        par_f = {}
        for r, brut in zip(lignes, clairs):
            n = int.from_bytes(brut[:4], "big")
            sous = par_f.setdefault(r["filiale"], {"ids": [], "esp": [], "doc": [], "pay": [], "vec": []})
            sous["vec"].append(np.frombuffer(brut[4:4 + 2 * n], dtype=np.float16).astype(np.float32))
            for k, v in (("ids", r["id"]), ("esp", r["espace"]), ("doc", r["doc_id"]), ("pay", json.loads(brut[4 + 2 * n:]))):
                sous[k].append(v)
        m = {}
        for f, sous in par_f.items():
            vec = sous.pop("vec")
            self._figer(sous, np.vstack(vec))
            m[f] = sous
        self.mem[coll] = m
        return m

    async def upsert(self, coll, points):
        import numpy as np
        from .coffre import COFFRE, proteger_passages
        prot = [(p, f) for p in points if (f := self._proprietaire(p))]
        libres = [p for p in points if not self._proprietaire(p)]
        if libres:
            await self.base.upsert(coll, libres)
        prot = [(p, f) for p, f in prot if not self._sans_vecteurs(f)]  # « vecteurs: aucun » : rien n'est gardé
        if not prot:
            return
        m = await self._charger(coll)
        # texte du passage : chiffré AVANT d'entrer en mémoire ou en base (un lot par filiale)
        payloads = [c for c, _ in proteger_passages([(p["payload"], f) for p, f in prot])]
        lignes, par_f = [], {}
        for (p, f), pay in zip(prot, payloads):
            par_f.setdefault(f, []).append((p, pay))
        for f, lot in par_f.items():
            v = np.asarray([p["vector"] for p, _ in lot], dtype=np.float32)
            v = v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-12)
            g = self._graine(f)
            v = rotation(g, v) if g else v
            v = v.astype(np.float16)
            sous = m.setdefault(f, {"ids": [], "esp": [], "doc": [], "pay": [], "mat": np.zeros((0, v.shape[1]), np.float32)})
            garde = [i for i, x in enumerate(sous["ids"]) if x not in {p["id"] for p, _ in lot}]
            for k in ("ids", "esp", "doc", "pay"):
                sous[k] = [sous[k][i] for i in garde]
            base = sous["mat"][garde] if len(garde) else np.zeros((0, v.shape[1]), np.float32)
            bruts = []
            for (p, pay), row in zip(lot, v):
                bruts.append(len(row).to_bytes(4, "big") + row.tobytes() + json.dumps(pay, ensure_ascii=False, default=str).encode())
                for k, val in (("ids", p["id"]), ("esp", p["payload"]["espace"]), ("doc", p["payload"].get("doc_id")), ("pay", pay)):
                    sous[k].append(val)
            self._figer(sous, np.vstack([base, v.astype(np.float32)]) if base.shape[1] == v.shape[1] else v.astype(np.float32))
            for (p, _), ct in zip(lot, COFFRE.chiffrer_lot(f, bruts)):
                lignes.append({"id": p["id"], "coll": coll, "filiale": f, "espace": p["payload"]["espace"],
                               "doc_id": p["payload"].get("doc_id"), "donnees": ct})
        await self.store.put_vecteurs(lignes)

    async def search(self, coll, vector, limit=30, espaces=None):
        import numpy as np
        from .coffre import CoffreIndisponible, ouvrir_passages, signaler_degrade
        out = await self.base.search(coll, vector, limit, espaces)
        if not groupe.actif():
            return out
        m = await self._charger(coll)
        q = np.asarray(vector, dtype=np.float32)
        q = q / (np.linalg.norm(q) or 1.0)
        prot = []
        for f, sous in m.items():
            ok = np.array([not espaces or e in espaces for e in sous["esp"]], dtype=bool)
            if not sous["mat"].shape[0] or not ok.any():
                continue
            try:
                g = self._graine(f)  # demandée au coffre pour CETTE recherche, puis oubliée
            except CoffreIndisponible as e:
                signaler_degrade(f, e)
                continue
            qf = rotation(g, q)[0] if g else q
            del g
            if qf.shape[0] != sous["mat"].shape[1]:
                continue
            sc = np.where(ok, sous["mat"] @ qf, -np.inf)
            k = min(limit, len(sc))
            top = np.argpartition(-sc, k - 1)[:k]
            prot += [(sous["ids"][i], float(sc[i]), sous["pay"][i]) for i in top if np.isfinite(sc[i])]
        prot = sorted(prot, key=lambda x: -x[1])[:limit]
        try:
            ouverts = ouvrir_passages([p for _, _, p in prot])
        except CoffreIndisponible as e:
            for pid, _, p in prot:
                signaler_degrade(groupe.proprietaire(p.get("espace", "")), e)
            ouverts, prot = [], []
        out += [(pid, sc, o) for (pid, sc, _), o in zip(prot, ouverts)]
        return sorted(out, key=lambda x: -x[1])[:limit]

    async def delete_doc(self, coll, doc_id):
        await self.base.delete_doc(coll, doc_id)
        await self.store.delete_vecteurs_doc(coll, doc_id)
        for sous in (self.mem.get(coll) or {}).values():
            garde = [i for i, d in enumerate(sous["doc"]) if d != doc_id]
            for k in ("ids", "esp", "doc", "pay"):
                sous[k] = [sous[k][i] for i in garde]
            self._figer(sous, sous["mat"][garde])

    async def drop(self, coll):
        await self.base.drop(coll)
        await self.store.drop_vecteurs(coll)
        self.mem.pop(coll, None)

    def etat(self):
        return {c: {"vecteurs": sum(s["mat"].shape[0] for s in m.values()),
                    "memoire_mo": round(sum(s["mat"].nbytes for s in m.values()) / 1e6, 1),
                    "rotation": settings.VECTEURS_ROTATION} for c, m in self.mem.items()}


class MemIndex:
    def __init__(self):
        self.data = {}

    async def upsert(self, coll, points):
        points = proteger_points(points)
        self.data.setdefault(coll, {}).update({p["id"]: (p["vector"], p["payload"]) for p in points})

    async def search(self, coll, vector, limit=30, espaces=None):
        out = []
        for pid, (v, p) in self.data.get(coll, {}).items():
            if espaces and p["espace"] not in espaces:
                continue
            out.append((pid, sum(a * b for a, b in zip(v, vector)), ouvrir_passage(p)))
        return sorted(out, key=lambda x: -x[1])[:limit]

    async def drop(self, coll):
        self.data.pop(coll, None)

    async def delete_doc(self, coll, doc_id):
        d = self.data.get(coll, {})
        for k in [k for k, (_, p) in d.items() if p["doc_id"] == doc_id]:
            d.pop(k)


# ─────────────────────────────────────────────────────────────────────────────
#  Extraction et découpage
# ─────────────────────────────────────────────────────────────────────────────
TEXT_TYPES = (".txt", ".md", ".markdown", ".csv", ".json", ".log")


def html_to_md(raw):
    raw = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", "", raw)
    raw = re.sub(r"(?i)<h([1-4])[^>]*>(.*?)</h\1>", lambda m: "\n" + "#" * int(m.group(1)) + " " + m.group(2) + "\n", raw)
    raw = re.sub(r"(?i)<(br|/p|/li|/tr)[^>]*>", "\n", raw)
    return html.unescape(re.sub(r"<[^>]+>", "", raw))


def extract_leger(filename, raw: bytes):
    """Extraction sans Docling (profil sobre) : PDF à couche texte, Word, Excel — en pur Python, sans OCR."""
    import io
    low = filename.lower()
    if low.endswith(".pdf"):
        from pypdf import PdfReader
        pages = [(p.extract_text() or "").strip() for p in PdfReader(io.BytesIO(raw)).pages]
        md = "\n\n".join(f"## Page {i}\n\n{t}" for i, t in enumerate(pages, 1) if t)
        if len(md) < 40:
            raise ValueError("PDF sans couche texte (document scanné) : l'OCR demande Docling, coupé par le profil "
                             "sobre (sobriete.docling: true pour le réactiver).")
        return md
    if low.endswith(".docx"):
        import docx
        out = []
        for p in docx.Document(io.BytesIO(raw)).paragraphs:
            t, st = p.text.strip(), (p.style.name or "").lower() if p.style is not None else ""
            if t:
                m = re.search(r"(heading|titre)\s*(\d)", st)
                out.append(("#" * min(int(m.group(2)), 4) + " " + t) if m else t)
        return "\n\n".join(out)
    if low.endswith(".xlsx"):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        out = []
        for ws in wb.worksheets:
            rows = [[("" if v is None else str(v)) for v in r] for r in ws.iter_rows(values_only=True)]
            rows = [r for r in rows if any(r)]
            if rows:
                out.append(f"## {ws.title}\n\n" + "\n".join("| " + " | ".join(r) + " |" for r in rows))
        return "\n\n".join(out)
    raise ValueError("Format non pris en charge sans Docling (profil sobre) : PDF texte, Word (.docx), Excel (.xlsx), "
                     "texte et HTML seulement.")


async def extract(filename, raw: bytes, mime: str):
    """Retourne le document en Markdown (Docling pour PDF/Office/images, natif pour le texte)."""
    low = filename.lower()
    if low.endswith(TEXT_TYPES):
        return raw.decode("utf-8", errors="replace")
    if low.endswith((".html", ".htm")):
        return html_to_md(raw.decode("utf-8", errors="replace"))
    if not settings.DOCLING_ON or (settings.DEMO and low.endswith((".pdf", ".docx", ".xlsx"))):
        return extract_leger(filename, raw)
    if settings.DEMO:
        raise ValueError("En démonstration, seuls les formats texte (TXT, MD, CSV, HTML) sont acceptés : "
                         "PDF, Word, PowerPoint et images passent par Docling (CODEX) en production.")
    async with httpx.AsyncClient(timeout=900) as c:
        r = await c.post(settings.DOCLING_URL + settings.DOCLING_PATH,
                         files={"files": (filename, raw, mime or "application/octet-stream")},
                         data={"to_formats": "md", "do_ocr": "true", "ocr_lang": "fr,en",
                               "table_mode": "accurate", "image_export_mode": "placeholder"})
    if r.status_code != 200:
        raise ValueError(f"Extraction Docling impossible ({r.status_code}) : {r.text[:200]}")
    return (r.json().get("document") or {}).get("md_content") or ""


def chunk(md: str, size=None, overlap=None):
    """Découpage structurel : sections Markdown → paragraphes → phrases, avec recouvrement."""
    size, overlap = size or settings.CHUNK_CHARS, overlap or settings.CHUNK_OVERLAP
    out, path = [], []
    blocks = re.split(r"(?m)^(#{1,4} .+)$", md)
    for block in blocks:
        m = re.match(r"^(#{1,4}) (.+)$", (block or "").strip())
        if m:
            lvl = len(m.group(1))
            path = path[:lvl - 1] + [m.group(2).strip(" #*")]
            continue
        text = re.sub(r"\n{3,}", "\n\n", (block or "").strip())
        text = re.sub(r"(?<!\n)\n(?![\n#|>*\-•]|\d+[.)] )", " ", text)  # recolle les lignes coupées
        if len(text) < 20:
            continue
        section = " › ".join(path)
        paras = [p.strip() for p in text.split("\n\n") if p.strip()]
        cur = ""
        for p in paras:
            pieces = [p] if len(p) <= size else re.split(r"(?<=[.!?;])\s+", p)
            for piece in pieces:
                if len(cur) + len(piece) + 2 > size and cur:
                    out.append({"section": section, "text": cur.strip()})
                    tail = cur[-overlap:]
                    cur = tail[tail.find(" ") + 1:] + "\n\n" if overlap else ""
                cur += piece + "\n\n"
        if cur.strip():
            out.append({"section": section, "text": cur.strip()})
    return out


# ─────────────────────────────────────────────────────────────────────────────
#  Contrôle d'injection : voir injection.py (règles + avis du modèle)
# ─────────────────────────────────────────────────────────────────────────────
def _plain(text):
    return injection.plain(text)


def injection_signals(text):
    return injection.analyse(text)["suspects"]


# ─────────────────────────────────────────────────────────────────────────────
#  Moteur CODEX
# ─────────────────────────────────────────────────────────────────────────────
ACTIFS = ("pret", "quarantaine", "indexation")


class Codex:
    """Cycle de vie d'un document : indexation → prêt (ou quarantaine → libéré → prêt) → remplacé par
    sa version suivante. Seuls les documents « prêts » sont cherchables."""

    def __init__(self, store, llm):
        self.store, self.llm = store, llm
        self.index = IndexProtege(MemIndex() if settings.DEMO else QdrantIndex(), store)
        from .originaux import make
        self.originals = make(store)

    async def _doc(self, doc_id):
        return next((d for d in await self.store.list_documents() if d["id"] == doc_id), None)

    # ── Index physique et modèle d'embeddings ─────────────────────────────────
    # Chaque collection logique (« connaissance ») pointe vers une collection physique de l'index vectoriel,
    # construite avec UN modèle d'embeddings. Changer de modèle sans réindexer comparerait des vecteurs
    # incomparables : la recherche sémantique est alors suspendue (lexicale seule, signalée) jusqu'à la
    # réindexation, qui construit une nouvelle collection physique puis bascule d'un coup.
    async def meta(self, coll):
        m = await self.store.get_object("codex_index", coll)
        if not m:
            m = {"modele": settings.EMBED_MODEL, "physique": coll, "etat": "ok"}
            await self.store.put_object("codex_index", coll, m)
        if m.get("modele") != settings.EMBED_MODEL and m.get("etat") == "ok":
            m["etat"] = "reindexation_requise"
            await self.store.put_object("codex_index", coll, {k: v for k, v in m.items()
                                                               if k not in ("id", "owner", "created_at", "updated_at")})
            await audit.record("codex.modele_change", "SOVRA", coll, ancien=m.get("modele"), nouveau=settings.EMBED_MODEL)
            await notifications.notify("codex.reindexation", f"Modèle d'embeddings changé : réindexation de « {coll} »",
                                       f"{m.get('modele')} → {settings.EMBED_MODEL}. Recherche sémantique suspendue "
                                       "(recherche lexicale seule) jusqu'à la fin de la réindexation.",
                                       roles=["sovra-admin"], lien="connaissance", niveau="alerte",
                                       cle=f"reidx:{coll}:{settings.EMBED_MODEL}")
        return m

    async def dense_ok(self, coll):
        return (await self.meta(coll)).get("etat") == "ok"

    async def phys(self, coll):
        return (await self.meta(coll))["physique"]

    async def reindex(self, coll, par="SOVRA"):
        """Reconstruit l'index vectoriel avec le modèle d'embeddings actuel, depuis le contenu conservé, dans une
        NOUVELLE collection physique ; bascule ensuite et supprime l'ancienne. Pendant ce temps : lexical seul."""
        m = await self.meta(coll)
        if m.get("modele") == settings.EMBED_MODEL and m.get("etat") == "ok":
            return {"collection": coll, "deja_a_jour": True}
        old = m["physique"]
        new = f"{coll}__{hashlib.sha256(settings.EMBED_MODEL.encode()).hexdigest()[:8]}"
        if new == old:
            new += "b"
        await self.store.put_object("codex_index", coll, {**{k: v for k, v in m.items() if k not in (
            "id", "owner", "created_at", "updated_at")}, "etat": "reindexation", "cible": new})
        docs = [d for d in await self.store.list_documents(coll) if d["status"] == "pret"]
        n = 0
        for d in docs:
            chunks = await self.store.chunks_of(d["id"])
            for i in range(0, len(chunks), 32):
                part = chunks[i:i + 32]
                vecs = await self.llm.embed([c["text"] for c in part])
                await self.index.upsert(new, [{"id": c["id"], "vector": v, "payload": dict(c)} for c, v in zip(part, vecs)])
                n += len(part)
        await self.store.put_object("codex_index", coll, {"modele": settings.EMBED_MODEL, "physique": new, "etat": "ok",
                                                          "precedent": {"modele": m.get("modele"), "physique": old},
                                                          "reindexe_le": audit.now(), "passages": n})
        if old != new:
            await self.index.drop(old)
        await audit.record("codex.reindexation", par, coll, modele=settings.EMBED_MODEL, documents=len(docs), passages=n)
        await notifications.notify("codex.reindexation_fin", f"Réindexation de « {coll} » terminée",
                                   f"{len(docs)} documents, {n} passages ({settings.EMBED_MODEL}). Recherche sémantique rétablie.",
                                   roles=["sovra-admin"], lien="connaissance", cle=f"reidxfin:{coll}:{settings.EMBED_MODEL}")
        return {"collection": coll, "documents": len(docs), "passages": n, "physique": new}

    async def check_embeddings(self):
        """Au démarrage de l'instance de traitement : réindexe toute collection construite avec un autre modèle."""
        out = []
        for c in await self.store.collections():
            if not await self.dense_ok(c["name"]):
                out.append(await self.reindex(c["name"]))
        return out

    async def ingest(self, job_id, filename, raw, mime, collection, espace, titre, user):
        st = self.store
        try:
            sha = hashlib.sha256(raw).hexdigest()
            titre = titre or re.sub(r"\.[a-z0-9]+$", "", filename, flags=re.I)
            docs = await st.list_documents(collection)
            # doublon cherché dans le SEUL domaine de l'espace (filiale, régulateur ou groupe) : signaler un doublon
            # d'une autre filiale révélerait l'existence et le titre de ses documents
            docs_dom = [d for d in docs if groupe.domaine(d["espace"]) == groupe.domaine(espace)]
            if dup := next((d for d in docs_dom if d.get("sha256") == sha and d["status"] in ACTIFS), None):
                raise ValueError(f"document identique déjà présent : « {dup['titre']} » "
                                 f"(version {dup.get('version') or 1}, espace {dup['espace']})")
            # même titre, même espace : c'est une NOUVELLE VERSION, qui remplacera la précédente
            prev = next((d for d in docs if d["titre"] == titre and d["espace"] == espace
                         and d["status"] in ("pret", "quarantaine")), None)
            # fichier d'origine conservé (sans doublon ; chiffré avec la clé de la filiale) : rétablissement, réindexation
            await self.originals.put(sha, raw, groupe.proprietaire(espace))
            await st.update_job(job_id, status="extraction", progress=10, message="Extraction du contenu…")
            md = await extract(filename, raw, mime)
            parts = chunk(md)
            if not parts:
                raise ValueError("Aucun texte exploitable dans le document.")
            doc_id = new_id("doc_")
            await st.add_document({"id": doc_id, "collection": collection, "espace": espace, "titre": titre,
                                   "source": filename, "mime": mime, "size_bytes": len(raw), "status": "indexation",
                                   "created_by": user, "sha256": sha, "remplace": prev["id"] if prev else None,
                                   "version": (prev.get("version") or 1) + 1 if prev else 1})
            await st.add_chunks([{"id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{doc_id}/{i}")), "doc_id": doc_id,
                                  "collection": collection, "espace": espace, "section": p["section"], "titre": titre,
                                  "ord": i, "text": p["text"]} for i, p in enumerate(parts)])
            await st.update_job(job_id, doc_id=doc_id)
            await st.update_job(job_id, status="controle", progress=25, message="Contrôle des consignes cachées…")
            suspects = await self.inspect(md, [p["text"] for p in parts])
            await st.update_document(doc_id, chunks=len(parts))
            if suspects:
                await self.quarantine(await self._doc(doc_id), suspects, "ingestion")
                await st.update_job(job_id, status="termine", progress=100, message="Mis en quarantaine : "
                                    "consignes adressées à une IA détectées. Libération par la conformité requise.")
                return
            await self.activate(doc_id, job_id)
        except Exception as e:  # le job porte l'erreur, visible dans la console
            await st.update_job(job_id, status="erreur", progress=100, message=str(e)[:300])

    async def inspect(self, text, passages):
        """Règles (gratuites, tentatives grossières), puis — en production — avis du modèle sur chaque passage."""
        a = injection.analyse(text)
        if a["suspects"] or settings.DEMO or settings.INJECTION_JUDGE == "aucun":
            return a["suspects"]
        cible = passages if settings.INJECTION_JUDGE == "tous" else a["zone_grise"]
        return await injection.judge(self.llm, cible)

    async def quarantine(self, doc, suspects, origine):
        """Retire un document de la recherche ; son contenu est conservé pour examen et libération."""
        motif = "consignes adressées à une IA détectées : " + " | ".join(f"« {x} »" for x in suspects)
        await self.index.delete_doc(await self.phys(doc["collection"]), doc["id"])
        await self.store.update_document(doc["id"], status="quarantaine", motif=motif[:1000])
        await audit.record("document.quarantaine", "SOVRA", doc["id"], sha256=doc.get("sha256"),
                           extraits=len(suspects), origine=origine)
        await notifications.notify("document.quarantaine", f"Document en quarantaine : {doc['titre']}",
                                   "Consignes adressées à une IA détectées : examen et libération éventuelle.",
                                   roles=["conformite"], lien="connaissance", niveau="action", cle=f"qua:{doc['id']}")

    async def rescan(self, user_name):
        """Réanalyse de toute la base avec les détecteurs actuels (après leur amélioration, ou par précaution)."""
        n, flagged = 0, []
        for d in await self.store.list_documents():
            if d["status"] != "pret" or d.get("libere_par"):  # libéré par la conformité : décision humaine respectée
                continue
            n += 1
            chunks = await self.store.chunks_of(d["id"])
            suspects = await self.inspect("\n\n".join(c["text"] for c in chunks), [c["text"] for c in chunks])
            if suspects:
                await self.quarantine(d, suspects, "reanalyse")
                flagged.append({"id": d["id"], "titre": d["titre"]})
        await audit.record("codex.reanalyse", user_name, None, documents=n, quarantaines=len(flagged))
        return {"analyses": n, "quarantaines": flagged}

    async def activate(self, doc_id, job_id=None):
        """Vectorise et rend cherchable ; retire ensuite la version précédente (jamais de trou entre les deux)."""
        st, doc = self.store, await self._doc(doc_id)
        chunks = await st.chunks_of(doc_id)
        if job_id:
            await st.update_job(job_id, status="vectorisation", progress=40,
                                message=f"{len(chunks)} passages — calcul des embeddings…")
        if await self.dense_ok(doc["collection"]):  # pendant une réindexation : la réindexation l'inclura
            vecs = []
            for i in range(0, len(chunks), 32):
                vecs += await self.llm.embed([c["text"] for c in chunks[i:i + 32]])
                if job_id:
                    await st.update_job(job_id, progress=40 + int(45 * min(i + 32, len(chunks)) / len(chunks)))
            await self.index.upsert(await self.phys(doc["collection"]), [{"id": c["id"], "vector": v, "payload": dict(c)}
                                                                          for c, v in zip(chunks, vecs)])
        await st.update_document(doc_id, status="pret", chunks=len(chunks))
        old = doc.get("remplace") and await self._doc(doc["remplace"])
        if old and old["status"] in ("pret", "quarantaine"):
            await self.index.delete_doc(await self.phys(old["collection"]), old["id"])  # contenu conservé : rétablissement possible
            await st.update_document(old["id"], status="remplace", remplace_par=doc_id)
            await audit.record("document.remplacement", "SOVRA", old["id"], par=doc_id,
                               version=doc.get("version"), sha256=doc.get("sha256"))
        ctl = await check_targets(st, self, doc) if old else None
        if job_id:
            v = doc.get("version") or 1
            await st.update_job(job_id, status="termine", progress=100,
                                message=f"{len(chunks)} passages indexés" + (f" — version {v}, remplace la {v - 1}"
                                                                             if old else "")
                                + (f" ⚠ {len(ctl['perdus'])} question(s) du jeu de recherche ne trouvent plus ce document"
                                   if ctl and ctl["perdus"] else ""))

    async def current_of(self, doc):
        """Version en vigueur de la même lignée (même collection, même espace, même titre)."""
        return next((d for d in await self.store.list_documents(doc["collection"]) if d["titre"] == doc["titre"]
                     and d["espace"] == doc["espace"] and d["status"] == "pret" and d["id"] != doc["id"]), None)

    async def request_restore(self, doc_id, motif, user):
        """Une version remplacée ne revient en vigueur que par une DÉCISION (circuit à quatre yeux)."""
        doc = await self._doc(doc_id)
        if not doc or doc["status"] != "remplace":
            raise LookupError("Seule une version remplacée peut être rétablie")
        if not await self.store.chunks_of(doc_id) and not await self.rebuild(doc):
            raise LookupError("Contenu de cette version non conservé (remplacée avant la version 3.7) : reversez son "
                              "fichier d'origine (« Fournir l'original ») ; il sera vérifié par son empreinte SHA-256")
        if doc.get("retablissement_demande"):
            raise PermissionError("Une demande de rétablissement est déjà en attente")
        if len((motif or "").strip()) < 10:
            raise ValueError("Motif obligatoire (10 caractères au moins)")
        cur = await self.current_of(doc)
        a = await self.store.create_approval({
            "id": new_id("act_"), "kind": "retablissement_document", "risk": "eleve",
            "title": f"Rétablir la version {doc.get('version') or 1} de « {doc['titre']} »",
            "summary": (f"Remplacerait la version {cur.get('version')} actuellement en vigueur. " if cur else
                        "Aucune version n'est en vigueur actuellement. ") + f"Motif : {motif.strip()}",
            "payload": {"doc_id": doc_id, "sha256": doc.get("sha256"), "actuel": cur["id"] if cur else None,
                        "espace": doc["espace"]},
            "requested_by": user.get("name"), "assistant": "codex"})
        await self.store.update_document(doc_id, retablissement_demande=a["id"])
        await audit.record("document.demande_retablissement", user.get("name"), doc_id, demande=a["id"])
        return a

    async def rebuild(self, doc):
        """Reconstitue le contenu d'une version à partir de son fichier d'origine conservé (s'il l'est)."""
        raw = doc.get("sha256") and await self.originals.get(doc["sha256"], groupe.proprietaire(doc["espace"]))
        if not raw:
            return False
        parts = chunk(await extract(doc.get("source") or "document.md", raw, doc.get("mime")))
        await self.store.add_chunks([{"id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{doc['id']}/{i}")), "doc_id": doc["id"],
                                      "collection": doc["collection"], "espace": doc["espace"], "section": p["section"],
                                      "titre": doc["titre"], "ord": i, "text": p["text"]} for i, p in enumerate(parts)])
        return bool(parts)

    async def supply_original(self, doc_id, raw, user):
        """Reversement du fichier d'origine d'une ancienne version : accepté seulement s'il est IDENTIQUE
        (même empreinte SHA-256 que celle enregistrée au premier versement)."""
        doc = await self._doc(doc_id)
        if not doc or not doc.get("sha256"):
            raise LookupError("Empreinte d'origine inconnue pour ce document : impossible de vérifier un reversement")
        sha = hashlib.sha256(raw).hexdigest()
        if sha != doc["sha256"]:
            raise PermissionError("Ce fichier n'est pas l'original : son empreinte SHA-256 diffère de celle enregistrée")
        await self.originals.put(sha, raw, groupe.proprietaire(doc["espace"]))
        if not await self.store.chunks_of(doc_id):
            await self.rebuild(doc)
        await audit.record("document.original_reverse", user.get("name"), doc_id, sha256=sha)
        return {"ok": True, "passages": len(await self.store.chunks_of(doc_id))}

    async def on_decision(self, approval):
        """Crochet du circuit de décision : rétablit EXACTEMENT la version demandée, si rien n'a changé depuis."""
        p = approval.get("payload") or {}
        doc = await self._doc(p.get("doc_id"))
        if not doc or doc.get("retablissement_demande") != approval["id"]:
            return
        await self.store.update_document(doc["id"], retablissement_demande=None)
        if approval["status"] != "approuvee":
            return
        cur = await self.current_of(doc)
        if (cur["id"] if cur else None) != p.get("actuel") or doc["status"] != "remplace":
            await audit.record("document.retablissement_annule", "SOVRA", doc["id"],
                               motif="la version en vigueur a changé depuis la demande")
            return
        await self.activate(doc["id"])  # revectorise depuis le contenu conservé
        await self.store.update_document(doc["id"], remplace_par=None, retabli_par=approval.get("decided_by"))
        if cur:
            await self.index.delete_doc(await self.phys(cur["collection"]), cur["id"])
            await self.store.update_document(cur["id"], status="remplace", remplace_par=doc["id"])
        await audit.record("document.retablissement", approval.get("decided_by"), doc["id"], demande=approval["id"],
                           remplace=cur["id"] if cur else None, sha256=doc.get("sha256"))

    async def release(self, doc_id, user):
        """Sortie de quarantaine, par une autre personne que celle qui a versé le document."""
        doc = await self._doc(doc_id)
        if not doc or doc["status"] != "quarantaine":
            raise LookupError("Aucun document en quarantaine sous cette référence")
        if doc.get("created_by") == user.get("sub"):
            raise PermissionError("Libération par une autre personne que celle qui a versé le document")
        await self.store.update_document(doc_id, libere_par=user.get("name"))
        await self.activate(doc_id)
        return await self._doc(doc_id)

    async def delete(self, doc_id):
        doc = await self._doc(doc_id)
        if not doc:
            return False
        await self.index.delete_doc(await self.phys(doc["collection"]), doc_id)
        await self.store.delete_document(doc_id)
        await self.originals.release(doc.get("sha256"), groupe.proprietaire(doc["espace"]))  # plus référencé : supprimé
        return True

    async def _variants(self, query, history):
        """Reformulation autonome (historique) + requêtes alternatives (multi-query)."""
        qs = [query]
        if settings.DEMO or not settings.RAG_MULTIQUERY:
            return qs
        try:
            hist = "\n".join(f"{m['role']}: {m['content'][:300]}" for m in history[-4:]) if history else ""
            out = await self.llm.complete([{"role": "user", "content": (
                "Tu prépares une recherche documentaire bancaire. "
                + (f"Historique :\n{hist}\n\n" if hist else "")
                + f"Question : {query}\n\nDonne 2 reformulations autonomes et précises (synonymes métier, "
                  "sigles développés), une par ligne, sans numérotation ni commentaire.")}], max_tokens=160,
                task="reformulation")
            qs += [line.strip("-• ").strip() for line in out.splitlines() if len(line.strip()) > 8][:2]
        except Exception:
            pass
        return qs

    async def retrieve(self, query, collection=None, espaces=None, top_k=6, history=None):
        """Recherche hybride : dense (Qdrant) + lexicale (PostgreSQL FTS) → fusion RRF → reranking."""
        coll = collection or settings.DEFAULT_COLLECTION
        from .coffre import DEGRADES
        DEGRADES.set([])  # filiales écartées faute de coffre joignable : lues par l'appelant (avertissement)
        queries = await self._variants(query, history or [])
        if await self.dense_ok(coll):
            vecs = await self.llm.embed(queries)
            phys = await self.phys(coll)
            dense_lists = await asyncio.gather(*[self.index.search(phys, v, 30, espaces) for v in vecs])
        else:  # modèle d'embeddings changé, réindexation en attente ou en cours : lexical seul (signalé)
            dense_lists = []
        lex = await self.store.lexical_search(coll, " ".join(queries), 30, espaces)
        fused, payloads, signals = {}, {}, {}
        for lst, kind in [(dl, "semantique") for dl in dense_lists] + [(lex, "lexicale")]:
            for rank, (pid, _, payload) in enumerate(lst):
                pid = str(pid)
                fused[pid] = fused.get(pid, 0) + 1 / (60 + rank + 1)
                payloads[pid] = payload
                signals.setdefault(pid, set()).add(kind)
        cands = sorted(fused, key=lambda k: -fused[k])[:20]
        if not cands:
            return []
        scores = {}
        try:
            if not settings.RERANK_ON:  # profil sobre : pas de reclassement, fusion RRF seule
                raise RuntimeError("reclassement désactivé")
            # le passage AVEC son contexte (titre du document, section) : un passage « Délais » n'a de sens
            # qu'avec son titre « Traitement des réclamations »
            rr = await self.llm.rerank(query, [f"{payloads[c].get('titre') or ''} — {payloads[c].get('section') or ''}\n"
                                               f"{payloads[c]['text']}" for c in cands])
            scores = {cands[i]: s for i, s in rr.items()}
        except Exception:
            mx = max(fused[c] for c in cands)
            scores = {c: fused[c] / mx for c in cands}
        ranked = sorted(cands, key=lambda c: -scores.get(c, 0))
        out, ecartes = [], set()
        for c in ranked:
            s = scores.get(c, 0)
            if s < settings.RAG_MIN_SCORE and out:
                continue
            p = payloads[c]
            if p.get("doc_id") in ecartes:
                continue
            if sus := injection.analyse(p.get("text") or "")["suspects"]:  # défense en profondeur, à la lecture
                doc = await self._doc(p.get("doc_id"))
                if not (doc and doc.get("libere_par")):  # une libération décidée par un humain prime
                    ecartes.add(p.get("doc_id"))
                    if doc and doc["status"] == "pret":
                        await self.quarantine(doc, sus, "recherche")
                    continue
            out.append({"id": c, "doc_id": p.get("doc_id"), "titre": p.get("titre"), "section": p.get("section"),
                        "espace": p.get("espace"), "texte": p.get("text"), "score": round(float(s), 4),
                        "pertinence": round(max(0.0, min(1.0, float(s))), 3),
                        "signaux": sorted(signals.get(c, []))})
            if len(out) >= top_k:
                break
        return out


# ─────────────────────────────────────────────────────────────────────────────
#  Banc d'évaluation de la recherche : le bon document est-il trouvé, et à quel rang ?
# ─────────────────────────────────────────────────────────────────────────────
DEFAULT_RETRIEVAL_SUITE = Path(__file__).parent / "evals" / "recherche.yaml"
BANK_RETRIEVAL_SUITE = Path("/config/recherche.yaml")
ECHANTILLON_MIN = 30  # en dessous, l'intervalle de confiance est trop large pour conclure


def load_retrieval_suite_file():
    import yaml
    p = BANK_RETRIEVAL_SUITE if BANK_RETRIEVAL_SUITE.exists() else DEFAULT_RETRIEVAL_SUITE
    return yaml.safe_load(p.read_text())["cas"], str(p)


def load_retrieval_suite():  # compatibilité
    return load_retrieval_suite_file()


async def retrieval_suite(store):
    """Jeu validé dans la console (prioritaire) > recherche.yaml de la banque > jeu de démonstration."""
    o = await store.get_object("recherche_jeu", "banque")
    if o and o.get("cas"):
        return o["cas"], f"console (validé par {o.get('par')} le {o['updated_at'][:10]})", False
    cases, path = load_retrieval_suite_file()
    return cases, path, path == str(DEFAULT_RETRIEVAL_SUITE)


def wilson(k, n, z=1.96):
    """Intervalle de confiance à 95 % d'une proportion (Wilson) : honnête même sur un petit échantillon."""
    if not n:
        return [0.0, 1.0]
    p = k / n
    c = (p + z * z / (2 * n)) / (1 + z * z / n)
    h = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / (1 + z * z / n)
    return [round(max(0.0, c - h), 3), round(min(1.0, c + h), 3)]


async def evaluate_retrieval(codex, cases, collection=None, k=5):
    """hit@1, hit@k et MRR, sur l'index réel (toutes habilitations : c'est l'index qu'on mesure)."""
    rows = []
    for c in cases:
        hits = await codex.retrieve(c["question"], collection, None, k)
        want = c["attendu"].lower()
        rang = next((i + 1 for i, h in enumerate(hits) if want in (h.get("titre") or "").lower()), None)
        rows.append({"id": c["id"], "question": c["question"], "attendu": c["attendu"], "rang": rang,
                     "trouves": list(dict.fromkeys(h.get("titre") for h in hits))})
    n = len(rows)
    k1, kk = sum(r["rang"] == 1 for r in rows), sum(r["rang"] is not None for r in rows)
    docs = [d for d in await codex.store.list_documents(collection) if d["status"] == "pret"]
    couverts = {d["id"] for d in docs if any(c["attendu"].lower() in d["titre"].lower() for c in cases)}
    return {"cas": n, "k": k, "hit1": round(k1 / max(n, 1), 3), "hitk": round(kk / max(n, 1), 3),
            "mrr": round(sum(1 / r["rang"] for r in rows if r["rang"]) / max(n, 1), 3),
            "ic_hit1": wilson(k1, n), "ic_hitk": wilson(kk, n), "echantillon_faible": n < ECHANTILLON_MIN,
            "couverture": {"documents": len(docs), "couverts": len(couverts),
                           "non_couverts": sorted(d["titre"] for d in docs if d["id"] not in couverts)[:20]},
            "resultats": rows}


def compare(prev, cur):
    """Écart avec la mesure précédente, et cas qui ont reculé (rang moins bon ou perdu)."""
    if not prev:
        return None
    before = {r["id"]: r["rang"] for r in prev.get("resultats", [])}
    worse = [r["id"] for r in cur["resultats"] if r["id"] in before and (
        (r["rang"] or 99) > (before[r["id"]] or 99))]
    return {"hit1": round(cur["hit1"] - prev["hit1"], 3), "hitk": round(cur["hitk"] - prev["hitk"], 3),
            "mrr": round(cur["mrr"] - prev["mrr"], 3), "regressions": worse, "precedente": prev.get("le")}


async def record_measure(store, codex, par):
    """Mesure le banc de recherche, l'historise et notifie les reculs (console, mesure nocturne)."""
    cases, source, demo = await retrieval_suite(store)
    r = await evaluate_retrieval(codex, cases)
    hist = (await store.get_object("codex_eval_hist", "banque") or {}).get("mesures", [])
    r.update(jeu=source, jeu_demo=demo, le=audit.now(), par=par, ecart=compare(hist[-1] if hist else None, r))
    hist = (hist + [{k: r[k] for k in ("le", "par", "cas", "hit1", "hitk", "mrr", "jeu")}
                    | {"resultats": [{"id": x["id"], "rang": x["rang"]} for x in r["resultats"]]}])[-20:]
    await store.put_object("codex_eval_hist", "banque", {"mesures": hist})
    await store.put_object("codex_eval", "dernier", r)
    await audit.record("codex.evaluation", par, None, hit1=r["hit1"], hitk=r["hitk"], mrr=r["mrr"], cas=r["cas"], jeu=source)
    if r["ecart"] and r["ecart"]["regressions"]:
        await notifications.notify("codex.regression", f"Recherche : {len(r['ecart']['regressions'])} question(s) en recul",
                                   "Le bon document est moins bien classé qu'à la mesure précédente.",
                                   roles=["conformite"], lien="connaissance", niveau="alerte",
                                   cle=f"reg:{r['le'][:13]}:{','.join(r['ecart']['regressions'])}"[:200])
    return r


async def check_targets(store, codex, doc):
    """À chaque nouvelle version : les questions du jeu qui visent ce document le trouvent-elles encore ?"""
    cases, _, _ = await retrieval_suite(store)
    mine = [c for c in cases if c["attendu"].lower() in (doc["titre"] or "").lower()]
    if not mine:
        return None
    r = await evaluate_retrieval(codex, mine)
    perdus = [x for x in r["resultats"] if x["rang"] is None]
    out = {"cas": len(mine), "trouves_1er": sum(x["rang"] == 1 for x in r["resultats"]),
           "perdus": [x["question"] for x in perdus]}
    await store.update_document(doc["id"], controle_version=json.dumps(out, ensure_ascii=False))
    if perdus:
        await notifications.notify("codex.version_regression", f"Nouvelle version de « {doc['titre']} » : "
                                   f"{len(perdus)} question(s) ne la trouvent plus",
                                   " · ".join(out["perdus"])[:400], roles=["conformite"], lien="connaissance",
                                   niveau="alerte", cle=f"verreg:{doc['id']}")
    return out


async def suite_candidates(store, codex, cases, visibles=None, filiale=None):
    """Propositions pour le jeu de la banque : questions RÉELLES jugées utiles (avec le document cité), puis
    questions proposées pour les documents encore non couverts. Une personne relit et valide. Limitées au périmètre
    de la personne (visibles : titres lisibles ; filiale : questions posées dans sa filiale)."""
    have = {c["question"].strip().lower() for c in cases}
    out = []
    for o in await store.list_objects("candidat_recherche", 300):
        if visibles is not None and (o.get("document") not in visibles or (filiale and o.get("filiale") != filiale)):
            continue
        if o["question"].strip().lower() not in have and o.get("document"):
            out.append({"question": o["question"], "attendu": o["document"], "origine": "question réelle jugée utile",
                        "id": o["id"]})
    docs = [d for d in await store.list_documents() if d["status"] == "pret"
            and (visibles is None or d["titre"] in visibles)]
    covered = {c["attendu"].lower() for c in cases}
    for d in docs:
        if any(x in d["titre"].lower() for x in covered):
            continue
        chunks = await store.chunks_of(d["id"])
        for q in await _questions_for(codex, d, chunks):
            out.append({"question": q, "attendu": d["titre"], "origine": "proposée à partir du document",
                        "id": f"gen-{d['id']}-{len(out)}"})
    return out[:80]


async def _questions_for(codex, doc, chunks):
    if not settings.DEMO:
        try:
            txt = "\n\n".join(c["text"] for c in chunks[:3])[:3000]
            r = await codex.llm.complete([{"role": "user", "content": (
                "Voici un extrait d'un document interne de banque. Écris 2 questions qu'un collaborateur poserait et "
                "auxquelles ce document répond, SANS reprendre ses mots exacts (synonymes, formulation orale). "
                f"Une question par ligne, sans numérotation.\n\n<<<\n{txt}\n>>>")}], max_tokens=160,
                task="reformulation")
            qs = [x.strip(" -•\t") for x in (r or "").splitlines() if len(x.strip()) > 12]
            if qs:
                return qs[:2]
        except Exception:
            pass
    sections = list(dict.fromkeys(c["section"].split(" › ")[-1] for c in chunks if c.get("section")))
    return [f"Que dit notre documentation sur « {s.lower()} » ?" for s in sections[:2]] or [
        f"Que prévoit « {doc['titre']} » ?"]


async def note_gap(store, question, requete, assistant, user):
    """Question restée sans extrait pertinent : ce qu'il faudrait documenter (consultable par la conformité)."""
    try:
        await store.put_object("lacune", new_id("lac_"), {
            "question": (question or "")[:500], "requete": (requete or "")[:300], "assistant": assistant,
            "utilisateur": user.get("name")}, owner=user.get("sub"))
    except Exception:  # un relevé de lacune ne doit jamais faire échouer une réponse
        pass


def gaps_summary(rows):
    """Regroupe les lacunes par question normalisée, les plus fréquentes d'abord."""
    groups = {}
    for r in rows:
        key = re.sub(r"\s+", " ", _plain(r.get("question") or r.get("requete") or "")).strip(" ?.!")
        g = groups.setdefault(key, {"question": r.get("question") or r.get("requete"), "occurrences": 0,
                                    "assistants": set(), "derniere": r["created_at"]})
        g["occurrences"] += 1
        g["assistants"].add(r.get("assistant") or "—")
        g["derniere"] = max(g["derniere"], r["created_at"])
    out = sorted(({**g, "assistants": sorted(g["assistants"])} for g in groups.values()),
                 key=lambda g: g["derniere"], reverse=True)
    return sorted(out, key=lambda g: -g["occurrences"])  # tri stable : à fréquence égale, la plus récente d'abord
