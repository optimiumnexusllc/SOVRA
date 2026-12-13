"""SOVRA Core — sobriété à l'exécution : un CPU modeste se partage, une réponse déjà calculée ne se recalcule pas.

1. Admission à priorités : au plus CORTEX_CONCURRENCE requêtes simultanées vers le modèle (sur CPU, le plan de
   sobriété la cale sur le parallélisme d'Ollama). Au-delà, les requêtes attendent dans une file où les échanges
   interactifs passent avant les missions, et les missions avant les traitements de lot (évaluations, studio).
   Sans cela, une évaluation de 200 questions lancée à 10 h ralentit tous les guichets.
2. Cache des réponses documentaires : même question normalisée, même assistant, même collection, mêmes espaces
   autorisés et même état de la base documentaire → la réponse est rejouée sans solliciter le modèle. L'état de la
   base est une « génération » partagée entre processus, renouvelée à chaque changement de statut d'un document :
   une procédure mise à jour invalide immédiatement les réponses mises en cache. L'interaction reste tracée et
   journalisée comme les autres (origine marquée « cache »).
3. Partage entre processus et répliques : avec Valkey (BASTION), la file et le cache sont COMMUNS à tous les
   processus de SOVRA Core (et à toutes les répliques sur Kubernetes) — la limite de requêtes simultanées est
   globale et exacte. Places et attentes sont des baux renouvelés : un processus qui meurt ne bloque pas la file.
   Valkey indisponible : repli automatique sur la file et le cache locaux du processus, signalé par /api/sobriete.
"""
import asyncio
import json
import logging
import contextvars
import hashlib
import itertools
import re
import time
import unicodedata
import uuid
from collections import OrderedDict
from contextlib import asynccontextmanager

from . import settings

PRIORITES = {"interactif": 0, "mission": 1, "lot": 2}
PRIORITE = contextvars.ContextVar("sovra_priorite", default="interactif")
_TIENT = contextvars.ContextVar("sovra_tient_place", default=False)


def priorite_de(origine: str) -> str:
    o = origine or ""
    if o.startswith("mission"):
        return "mission"
    if o in ("studio", "evaluation", "lot") or o.startswith("eval"):
        return "lot"
    return "interactif"


def quota_filiale(capacite, filiale):
    """Part maximale de la capacité du modèle pour une filiale (groupe multi-filiales). Quota SOUPLE : une filiale
    au-delà de sa part n'est servie que si aucune autre filiale n'attend — la capacité n'est jamais gaspillée."""
    from . import groupe
    if not groupe.actif() or not filiale:
        return capacite
    c = groupe.config()
    part = ((c.get("filiales") or {}).get(filiale) or {}).get("part_modele") or c.get("part_modele_max", 0.5)
    return max(1, int(capacite * float(part)))


def cle_election(prio, sur_quota, en_cours_filiale, rang):
    """Ordre de service : filiales sous leur quota d'abord, puis priorité (guichet > mission > lot), puis la
    filiale la moins servie en ce moment, puis l'ordre d'arrivée."""
    return (1 if sur_quota else 0, prio, en_cours_filiale, rang)


class Admission:
    def __init__(self, capacite):
        self.capacite = max(1, int(capacite))
        self.en_cours = 0
        self.par_filiale = {}
        self._file, self._seq = [], itertools.count()  # [(prio, rang, filiale, fut)]
        self.stats = {p: {"servies": 0, "attentes": 0, "attente_totale_s": 0.0, "attente_max_s": 0.0}
                      for p in PRIORITES}
        self.stats_filiales = {}
        self.pic_file = 0

    def _prendre(self, fil):
        self.en_cours += 1
        if fil:
            self.par_filiale[fil] = self.par_filiale.get(fil, 0) + 1

    def _rendre(self, fil):
        self.en_cours -= 1
        if fil:
            self.par_filiale[fil] = max(0, self.par_filiale.get(fil, 0) - 1)

    def _liberer(self):
        self._file = [w for w in self._file if not w[3].done()]
        while self._file and self.en_cours < self.capacite:
            w = min(self._file, key=lambda w: cle_election(
                w[0], self.par_filiale.get(w[2], 0) >= quota_filiale(self.capacite, w[2]),
                self.par_filiale.get(w[2], 0), w[1]))
            self._file.remove(w)
            self._prendre(w[2])
            w[3].set_result(True)

    @asynccontextmanager
    async def place(self, priorite=None, filiale=None):
        if _TIENT.get():  # appel imbriqué dans une requête déjà admise : pas de seconde place (pas d'interblocage)
            yield
            return
        p = priorite or PRIORITE.get()
        p = p if p in PRIORITES else "interactif"
        t0 = time.monotonic()
        if self.en_cours < self.capacite and not self._file:
            self._prendre(filiale)
        else:
            fut = asyncio.get_running_loop().create_future()
            self._file.append((PRIORITES[p], next(self._seq), filiale, fut))
            self.pic_file = max(self.pic_file, len(self._file))
            try:
                await fut
            except asyncio.CancelledError:
                if fut.done() and not fut.cancelled():
                    self._rendre(filiale)
                    self._liberer()
                raise
            st, w = self.stats[p], time.monotonic() - t0
            st["attentes"] += 1
            st["attente_totale_s"] += w
            st["attente_max_s"] = max(st["attente_max_s"], w)
            if filiale:
                sf = self.stats_filiales.setdefault(filiale, {"servies": 0, "attente_totale_s": 0.0})
                sf["attente_totale_s"] += w
        self.stats[p]["servies"] += 1
        if filiale:
            self.stats_filiales.setdefault(filiale, {"servies": 0, "attente_totale_s": 0.0})["servies"] += 1
        jeton = _TIENT.set(True)
        try:
            yield
        finally:
            try:
                _TIENT.reset(jeton)
            except ValueError:  # flux refermé depuis un autre contexte : la place est rendue quand même
                pass
            self._rendre(filiale)
            self._liberer()

    def etat(self):
        attente = {p: sum(1 for x in self._file if x[0] == r) for p, r in PRIORITES.items()}
        return {"capacite": self.capacite, "en_cours": self.en_cours, "en_attente": attente, "pic_file": self.pic_file,
                "par_priorite": {p: {**s, "attente_moyenne_s": round(s["attente_totale_s"] / s["attentes"], 3)
                                     if s["attentes"] else 0.0, "attente_totale_s": round(s["attente_totale_s"], 3),
                                     "attente_max_s": round(s["attente_max_s"], 3)} for p, s in self.stats.items()},
                "par_filiale": {f: {"en_cours": self.par_filiale.get(f, 0), "quota": quota_filiale(self.capacite, f),
                                    "servies": v["servies"], "attente_totale_s": round(v["attente_totale_s"], 3)}
                                for f, v in self.stats_filiales.items()}}


log = logging.getLogger("sovra.sobriete")
PREFIXE = "sovra:sobriete:"

# Place libre et rang suffisant → la place est prise (atomique). Baux expirés (processus disparu) purgés d'abord.
LUA_PRENDRE = """
-- ARGV : jeton, capacité, maintenant, expiration du bail, rang, filiale, quota de la filiale du jeton
local now = tonumber(ARGV[3])
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now)
local perimes = redis.call('ZRANGEBYSCORE', KEYS[3], '-inf', now)
for _, t in ipairs(perimes) do redis.call('ZREM', KEYS[2], t); redis.call('ZREM', KEYS[3], t); redis.call('HDEL', KEYS[4], t) end
if redis.call('ZSCORE', KEYS[2], ARGV[1]) == false then
  redis.call('ZADD', KEYS[2], ARGV[5], ARGV[1])
  redis.call('HSET', KEYS[4], ARGV[1], ARGV[7])
end
redis.call('ZADD', KEYS[3], ARGV[4], ARGV[1])
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[2]) then return 0 end
-- places tenues par filiale (membre = filiale|uuid)
local tenues = {}
for _, h in ipairs(redis.call('ZRANGE', KEYS[1], 0, -1)) do
  local f = string.match(h, '^([^|]*)|') or ''
  tenues[f] = (tenues[f] or 0) + 1
end
-- élection : sous quota d'abord, puis priorité, puis filiale la moins servie, puis arrivée
local meilleur, mk = nil, nil
local file = redis.call('ZRANGE', KEYS[2], 0, -1, 'WITHSCORES')
for i = 1, #file, 2 do
  local t, rang = file[i], tonumber(file[i + 1])
  local f = string.match(t, '^([^|]*)|') or ''
  local q = tonumber(redis.call('HGET', KEYS[4], t) or '1000000')
  local n = tenues[f] or 0
  local sur = (f ~= '' and n >= q) and 1 or 0
  local prio = math.floor(rang / 1e13)
  local k = {sur, prio, n, rang}
  local mieux = (mk == nil)
  if not mieux then
    for j = 1, 4 do
      if k[j] < mk[j] then mieux = true break elseif k[j] > mk[j] then break end
    end
  end
  if mieux then meilleur, mk = t, k end
end
if meilleur == ARGV[1] then
  redis.call('ZREM', KEYS[2], ARGV[1]); redis.call('ZREM', KEYS[3], ARGV[1]); redis.call('HDEL', KEYS[4], ARGV[1])
  redis.call('ZADD', KEYS[1], ARGV[4], ARGV[1])
  return 1
end
return 0
"""
LUA_MAX = """
local cur = tonumber(redis.call('HGET', KEYS[1], ARGV[1]) or '0')
if tonumber(ARGV[2]) > cur then redis.call('HSET', KEYS[1], ARGV[1], ARGV[2]) end
return 1
"""


def connexion_valkey():
    if not settings.VALKEY_URL:
        return None
    try:
        import redis.asyncio as aioredis
        return aioredis.from_url(settings.VALKEY_URL, socket_timeout=2, socket_connect_timeout=2)
    except Exception:  # client absent : mode local
        return None


class AdmissionPartagee:
    """File à priorités commune à tous les processus, sur Valkey : baux de BAIL_S secondes, renouvelés."""
    BAIL_S = 60

    def __init__(self, redis, capacite, prefixe=PREFIXE):
        self.r, self.capacite = redis, max(1, int(capacite))
        self.k_places, self.k_file, self.k_vie, self.k_stats, self.k_quota = (
            prefixe + x for x in ("places", "file", "vie", "stats", "quota"))
        self._seq = itertools.count()

    async def _prendre(self, jeton, rang, quota=1000000):
        now = time.time()
        return int(await self.r.eval(LUA_PRENDRE, 4, self.k_places, self.k_file, self.k_vie, self.k_quota,
                                     jeton, self.capacite, now, now + self.BAIL_S, rang, "", quota))

    async def _renouveler(self, jeton):
        while True:
            await asyncio.sleep(self.BAIL_S / 3)
            try:
                await self.r.zadd(self.k_places, {jeton: time.time() + self.BAIL_S}, xx=True)
            except Exception:
                pass

    @asynccontextmanager
    async def place(self, priorite, filiale=None):
        jeton, t0 = f"{filiale or ''}|{uuid.uuid4().hex}", time.monotonic()
        quota = quota_filiale(self.capacite, filiale) if filiale else 1000000
        # rang : priorité d'abord, puis ordre d'arrivée (millisecondes + compteur local)
        rang = PRIORITES[priorite] * 1e13 + int(time.time() * 1000) + (next(self._seq) % 1000) / 1000
        attendu, pause = False, 0.05
        try:
            while not await self._prendre(jeton, rang, quota):
                attendu = True
                await asyncio.sleep(pause)
                pause = min(pause * 1.5, 0.5)
        except BaseException:
            try:
                await self.r.zrem(self.k_file, jeton)
                await self.r.zrem(self.k_vie, jeton)
                await self.r.zrem(self.k_places, jeton)
                await self.r.hdel(self.k_quota, jeton)  # sinon l'entrée de quota de la demande abandonnée reste
            except Exception:
                pass
            raise
        w = time.monotonic() - t0
        try:
            p = self.r.pipeline()
            p.hincrby(self.k_stats, f"{priorite}:servies", 1)
            if filiale:
                p.hincrby(self.k_stats, f"filiale:{filiale}:servies", 1)
                p.hincrbyfloat(self.k_stats, f"filiale:{filiale}:attente_totale_s", w)
            if attendu:
                p.hincrby(self.k_stats, f"{priorite}:attentes", 1)
                p.hincrbyfloat(self.k_stats, f"{priorite}:attente_totale_s", w)
            await p.execute()
            if attendu:
                await self.r.eval(LUA_MAX, 1, self.k_stats, f"{priorite}:attente_max_s", w)
        except Exception:
            pass
        bail = asyncio.create_task(self._renouveler(jeton))
        try:
            yield
        finally:
            bail.cancel()
            try:
                await self.r.zrem(self.k_places, jeton)
            except Exception:  # le bail expirera de lui-même
                pass

    async def etat(self):
        now = time.time()
        await self.r.zremrangebyscore(self.k_places, "-inf", now)
        en_cours = await self.r.zcard(self.k_places)
        attente = {p: await self.r.zcount(self.k_file, r * 1e13, (r + 1) * 1e13 - 1) for p, r in PRIORITES.items()}
        st = {k.decode() if isinstance(k, bytes) else k: float(v) for k, v in (await self.r.hgetall(self.k_stats)).items()}
        par = {}
        for p in PRIORITES:
            n = int(st.get(f"{p}:attentes", 0))
            par[p] = {"servies": int(st.get(f"{p}:servies", 0)), "attentes": n,
                      "attente_totale_s": round(st.get(f"{p}:attente_totale_s", 0.0), 3),
                      "attente_moyenne_s": round(st.get(f"{p}:attente_totale_s", 0.0) / n, 3) if n else 0.0,
                      "attente_max_s": round(st.get(f"{p}:attente_max_s", 0.0), 3)}
        tenues = {}
        for h in await self.r.zrange(self.k_places, 0, -1):
            f = (h.decode() if isinstance(h, bytes) else h).split("|", 1)[0]
            if f:
                tenues[f] = tenues.get(f, 0) + 1
        fils = {k.split(":")[1] for k in st if k.startswith("filiale:")}
        par_fil = {f: {"en_cours": tenues.get(f, 0), "quota": quota_filiale(self.capacite, f),
                       "servies": int(st.get(f"filiale:{f}:servies", 0)),
                       "attente_totale_s": round(st.get(f"filiale:{f}:attente_totale_s", 0.0), 3)} for f in fils}
        return {"capacite": self.capacite, "en_cours": en_cours, "en_attente": attente,
                "pic_file": None, "par_priorite": par, "par_filiale": par_fil}


class AdmissionAdaptative:
    """File partagée (Valkey) si disponible ; sinon file locale du processus, avec reprise automatique."""
    REESSAI_S = 30

    def __init__(self, capacite, redis=None):
        self.local = Admission(capacite)
        self.partagee = AdmissionPartagee(redis, capacite) if redis is not None else None
        self._panne_depuis = None
        self.derniere_erreur = None

    @property
    def capacite(self):
        return self.local.capacite

    def _partagee_ok(self):
        if self.partagee is None:
            return False
        return self._panne_depuis is None or time.monotonic() - self._panne_depuis > self.REESSAI_S

    @asynccontextmanager
    async def place(self, priorite=None):
        if _TIENT.get():
            yield
            return
        p = priorite or PRIORITE.get()
        p = p if p in PRIORITES else "interactif"
        from . import groupe
        fil = groupe.courante()  # partage équitable de la capacité entre filiales
        if self._partagee_ok():
            cm = self.partagee.place(p, fil)
            try:
                await cm.__aenter__()
            except (asyncio.CancelledError, KeyboardInterrupt):
                raise
            except Exception as e:  # Valkey injoignable : repli local, signalé
                self._panne_depuis, self.derniere_erreur = time.monotonic(), str(e)[:200]
                log.warning("file partagée indisponible, repli local : %s", e)
            else:
                self._panne_depuis = None
                jeton = _TIENT.set(True)
                try:
                    yield
                finally:
                    try:
                        _TIENT.reset(jeton)
                    except ValueError:
                        pass
                    await cm.__aexit__(None, None, None)
                return
        async with self.local.place(p, fil):
            yield

    async def etat(self):
        if self._partagee_ok():
            try:
                return {**await self.partagee.etat(), "portee": "partagée (tous processus et répliques)"}
            except Exception as e:
                self._panne_depuis, self.derniere_erreur = time.monotonic(), str(e)[:200]
        return {**self.local.etat(), "portee": "processus courant" + (" (Valkey indisponible)" if self.partagee else ""),
                "erreur_partage": self.derniere_erreur}


VALKEY = connexion_valkey()
ADMISSION = AdmissionAdaptative(settings.CORTEX_CONCURRENCE, VALKEY)


# ── Cache des réponses documentaires ──────────────────────────────────────
def normaliser(q: str) -> str:
    q = unicodedata.normalize("NFKD", q or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s%€]", " ", q)).strip()


GEN_KIND, GEN_ID = "sobriete", "codex_generation"


async def generation(store) -> str:
    o = await store.get_object(GEN_KIND, GEN_ID)
    return (o or {}).get("g", "0")


async def renouveler_generation(store):
    """Appelée à chaque changement de statut d'un document : invalide les réponses en cache (tous processus)."""
    import uuid
    await store.put_object(GEN_KIND, GEN_ID, {"g": uuid.uuid4().hex})


class CacheReponses:
    """Cache des réponses documentaires vérifiées. Partagé via Valkey (expiration native, plafond d'entrées,
    compteurs globaux) ; local au processus si Valkey est absent ou en panne."""

    def __init__(self, duree_s=86400, entrees=2000, actif=True, redis=None, prefixe=PREFIXE + "cache:"):
        self.duree_s, self.entrees, self.actif = int(duree_s), int(entrees), bool(actif)
        self.r, self.prefixe = redis, prefixe
        self._d = OrderedDict()
        self.succes = self.echecs = 0
        self._panne_depuis = None

    @staticmethod
    def cle(assistant, question, collection, espaces, gen, modele=""):
        brut = "|".join([assistant or "", normaliser(question), collection or "", ",".join(sorted(espaces or [])),
                         gen, modele])
        return hashlib.sha256(brut.encode()).hexdigest()

    def _partage(self):
        return self.r is not None and (self._panne_depuis is None or time.monotonic() - self._panne_depuis > 30)

    def _panne(self, e):
        self._panne_depuis = time.monotonic()
        log.warning("cache partagé indisponible, repli local : %s", e)

    async def lire(self, cle):
        if not self.actif:
            return None
        if self._partage():
            try:
                v = await self.r.get(self.prefixe + cle)
                await self.r.incr(self.prefixe + ("succes" if v else "echecs"))
                if v:
                    await self.r.zadd(self.prefixe + "index", {cle: time.time()})
                return json.loads(v) if v else None
            except Exception as e:
                self._panne(e)
        e = self._d.get(cle)
        if e and time.time() - e["t"] < self.duree_s:
            self._d.move_to_end(cle)
            self.succes += 1
            return e["v"]
        if e:
            self._d.pop(cle, None)
        self.echecs += 1
        return None

    async def ecrire(self, cle, valeur):
        if not self.actif:
            return
        if self._partage():
            try:
                idx = self.prefixe + "index"
                await self.r.set(self.prefixe + cle, json.dumps(valeur, ensure_ascii=False), ex=max(1, self.duree_s))
                await self.r.zadd(idx, {cle: time.time()})
                await self.r.zremrangebyscore(idx, "-inf", time.time() - self.duree_s)
                trop = await self.r.zcard(idx) - self.entrees
                if trop > 0:  # les moins récemment utilisées sortent
                    for k, _ in await self.r.zpopmin(idx, trop):
                        await self.r.delete(self.prefixe + (k.decode() if isinstance(k, bytes) else k))
                return
            except Exception as e:
                self._panne(e)
        self._d[cle] = {"t": time.time(), "v": valeur}
        self._d.move_to_end(cle)
        while len(self._d) > self.entrees:
            self._d.popitem(last=False)

    async def etat(self):
        base = {"actif": self.actif, "capacite": self.entrees, "duree_s": self.duree_s}
        if self._partage():
            try:
                g = lambda v: int(v or 0)  # noqa: E731
                su, ec = g(await self.r.get(self.prefixe + "succes")), g(await self.r.get(self.prefixe + "echecs"))
                n = su + ec
                return {**base, "entrees": await self.r.zcard(self.prefixe + "index"), "succes": su, "echecs": ec,
                        "taux_succes": round(su / n, 3) if n else None, "portee": "partagée (tous processus et répliques)"}
            except Exception as e:
                self._panne(e)
        n = self.succes + self.echecs
        return {**base, "entrees": len(self._d), "succes": self.succes, "echecs": self.echecs,
                "taux_succes": round(self.succes / n, 3) if n else None,
                "portee": "processus courant" + (" (Valkey indisponible)" if self.r is not None else "")}


CACHE = CacheReponses(**{k: v for k, v in settings.CACHE_REPONSES.items() if k in ("duree_s", "entrees", "actif")},
                      redis=VALKEY)
