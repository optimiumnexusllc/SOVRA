"""SOVRA Core — qualité des réponses : contrôle automatique et banc d'évaluation métier.

Contrôle (chaque réponse) :
  • citations [n] présentes quand des sources existent, et toutes valides ;
  • chaque chiffre significatif de la réponse figure dans les éléments de preuve
    (sources citées, résultats d'outils, question) — sinon il est signalé « à vérifier ».
Banc d'évaluation : jeu de questions de référence rejoué à la demande, avec score par critère.
"""
import json
import re
import time
import unicodedata
from pathlib import Path

import yaml

from . import settings

NUM_RE = re.compile(r"(?<![\w\[])\d{1,3}(?:[   .]\d{3})+(?:,\d+)?|(?<![\w\[])\d+(?:[.,]\d+)?")
CITE_RE = re.compile(r"\[(\d{1,2})\]")


def _canon(tok):
    """'1 858,51' → '1858.51' ; '3,4' → '3.4' ; '12.500' (milliers) → '12500'."""
    t = tok.replace(" ", "").replace(" ", "").replace(" ", "")
    if re.fullmatch(r"\d{1,3}(\.\d{3})+", t):
        t = t.replace(".", "")
    t = t.replace(",", ".")
    try:
        v = float(t)
    except ValueError:
        return None
    return f"{v:.2f}".rstrip("0").rstrip(".")


def numbers(text):
    out = set()
    for m in NUM_RE.finditer(text or ""):
        tok = m.group(0)
        c = _canon(tok)
        if c is not None:
            out.add(c)
        if re.fullmatch(r"\d{1,3}\.\d{3}", tok):  # ambigu : « 2.674 » peut être un décimal (JSON)
            out.add(tok)
    return out


MOTS_VIDES = set("""avec dans pour sans sous vers chez entre leur leurs cette ceux celle celles elle elles nous vous
ils sont etre avoir fait faire plus moins tres tout tous toute toutes autre autres meme aussi ainsi alors donc mais
comme selon dont quand quel quelle quels quelles votre notre lors apres avant depuis peut doit sera etait the and
that this with from have been will your""".split())
NORMATIF = re.compile(r"\b(doit|doivent|obligatoire|obligatoirement|interdit|interdite|exige|exigee?s?|requise?s?|"
                      r"maximum|maximale?|minimum|minimale?|seuil|plafond|delai|est tenue?|sont tenue?s|necessaire)\b")
ABSTENTION = re.compile(r"\b(aucun|aucune|pas d|pas de)\W+(\w+\W+)?(document|extrait|information|element|source|"
                        r"reponse)|\bje n\W*ai (pas )?trouve|\bne (dispose|trouve) pas\b|\bn est pas (traite|documente)")
DEVISE = re.compile(r"^\s*(€|eur\b|euros?\b|%|xof\b|fcfa\b|f cfa\b|\$|usd\b|dt\b|mad\b)", re.I)


def _plain(t):
    t = unicodedata.normalize("NFKD", (t or "").lower())
    return re.sub(r"[’'`]", " ", "".join(ch for ch in t if not unicodedata.combining(ch)))


def _stems(t):
    """Racines grossières (5 premières lettres) des mots porteurs de sens : tolère pluriels et flexions."""
    return {w[:5] for w in re.findall(r"[a-z]{4,}", _plain(t)) if w not in MOTS_VIDES}


def _phrases(answer):
    body = re.sub(r"(?m)^>.*$", "", answer)
    out = []
    for line in body.splitlines():
        line = line.strip(" -*•#|\t")
        out += [p.strip() for p in re.split(r"(?<=[.!?])\s+(?=[A-ZÀ-Ý])", line) if p.strip()]
    return out


def _all_known(text, known):
    vals = [float(c) for c in (_canon(m.group(0)) for m in NUM_RE.finditer(text)) if c is not None and float(c) >= 10]
    return bool(vals) and all(any(abs(v - k) <= 0.5 + 1e-9 for k in known) for v in vals)


def verify(answer, evidence, n_sources, sources=None):
    """Retourne le verdict de vérification d'une réponse.
    sources : {n: texte de l'extrait n} — permet de contrôler qu'une citation [n] étaye bien SA phrase."""
    body = CITE_RE.sub(" ", answer)
    body = re.sub(r"(?m)^>.*$", "", body)  # mentions de service (blocs de citation)
    cites = {int(n) for n in CITE_RE.findall(answer)}
    invalid = sorted(n for n in cites if n < 1 or n > n_sources)
    known = [float(k) for k in numbers(" ".join(evidence))]
    known += [k * 100 for k in known if 0 < k <= 1]  # probabilités exprimées en pourcentage
    unverified = []
    for m in NUM_RE.finditer(body):
        c = _canon(m.group(0))
        if c is None or (float(c) < 10 and "." not in c):
            continue  # petits entiers (énumérations, durées courtes) ignorés
        tol = 0.5 * 10 ** -(len(c.split(".")[1]) if "." in c else 0) + 1e-9  # arrondi d'affichage toléré
        if any(abs(float(c) - k) <= tol for k in known):
            continue
        if 1900 <= float(c) <= 2100 and "." not in c and not DEVISE.match(body[m.end():]):
            continue  # années (mais « 1 900 € » est un montant)
        unverified.append(m.group(0).strip())
    unverified = sorted(set(unverified))

    non_etayees, non_sourcees = [], []
    if n_sources:
        src = {int(k): _stems(v) for k, v in (sources or {}).items()}
        for ph in _phrases(answer):
            ns = [int(n) for n in CITE_RE.findall(ph)]
            mots = _stems(CITE_RE.sub(" ", ph))
            if ns and src and len(mots) >= 4:
                appui = set().union(*(src.get(n, set()) for n in ns))
                if len(mots & appui) / len(mots) < 0.34:  # la phrase ne ressemble pas au passage qu'elle cite
                    non_etayees.append({"citations": ns, "phrase": ph[:200]})
            elif not ns and len(ph) > 40 and NORMATIF.search(_plain(ph)) and not ABSTENTION.search(_plain(ph)) \
                    and not _all_known(ph, known):  # une règle posée sans source (chiffres d'outils : déjà prouvés)
                non_sourcees.append(ph[:200])
    abstention = bool(ABSTENTION.search(_plain(body)))
    if n_sources and not cites and not (abstention and not unverified and not non_sourcees):
        statut = "non_source"
    elif invalid or unverified or non_etayees or non_sourcees:
        statut = "a_verifier"
    else:
        statut = "verifie"
    return {"statut": statut, "citations": sorted(cites), "citations_invalides": invalid,
            "chiffres_non_verifies": unverified[:10], "citations_non_etayees": non_etayees[:5],
            "affirmations_non_sourcees": non_sourcees[:5]}


def warning(v):
    """Avertissement inscrit DANS la réponse (il suit un copier-coller), en bloc de citation."""
    if v["statut"] == "verifie":
        return ""
    why = []
    if v["statut"] == "non_source":
        why.append("aucune source citée alors que des documents étaient disponibles")
    if v.get("chiffres_non_verifies"):
        why.append("chiffres absents des sources et des outils : " + ", ".join(v["chiffres_non_verifies"][:5]))
    if v.get("citations_invalides"):
        why.append("citations sans extrait correspondant : " + ", ".join(f"[{n}]" for n in v["citations_invalides"]))
    if v.get("citations_non_etayees"):
        why.append(f"{len(v['citations_non_etayees'])} phrase(s) dont la source citée ne traite pas le sujet")
    if v.get("affirmations_non_sourcees"):
        why.append(f"{len(v['affirmations_non_sourcees'])} affirmation(s) chiffrée(s) ou normative(s) sans source")
    return "\n\n> ⚠️ **Contrôle automatique : réponse à vérifier avant usage** — " + " ; ".join(why) + "."


def measure_verifier(cases):
    """Exactitude du vérificateur sur un jeu étiqueté ; « rappel » = part des réponses fautives signalées."""
    rows = []
    for c in cases:
        src = {int(k): v for k, v in (c.get("sources") or {}).items()}
        v = verify(c["reponse"], list(src.values()) + (c.get("outils") or []), len(src), src)
        rows.append({"id": c["id"], "attendu": c["attendu"], "obtenu": v["statut"]})
    bad = [r for r in rows if r["attendu"] != "verifie"]
    good = [r for r in rows if r["attendu"] == "verifie"]
    return {"cas": len(rows), "exactitude": round(sum(r["attendu"] == r["obtenu"] for r in rows) / max(len(rows), 1), 3),
            "rappel_defauts": round(sum(r["obtenu"] != "verifie" for r in bad) / max(len(bad), 1), 3),
            "fausses_alertes": sum(r["obtenu"] != "verifie" for r in good),
            "erreurs": [r for r in rows if r["attendu"] != r["obtenu"]]}


# ─────────────────────────────────────────────────────────────────────────────
DEFAULT_SUITE = Path(__file__).parent / "evals" / "reference.yaml"
BANK_SUITE = Path("/config/evaluation.yaml")


def load_suite():
    p = BANK_SUITE if BANK_SUITE.exists() else DEFAULT_SUITE
    return yaml.safe_load(p.read_text())["cas"], str(p)


async def run_case(runner, case, user, spec=None):
    """Joue un cas. Avec « spec » (brouillon du Studio) : exécution en bac à sable, sans effet de bord."""
    t0 = time.time()
    events = []
    async for ev in runner.run(case.get("assistant"), [{"role": "user", "content": case["question"]}], user,
                               mode=case.get("mode", "agent"), spec=spec, sandbox=spec is not None,
                               origin="studio" if spec is not None else "evaluation"):
        events.append(ev)
    text = "".join(e["text"] for e in events if e["type"] == "token")
    tools_used = [e["name"] for e in events if e["type"] == "tool_call"]
    sources = next((e["sources"] for e in events if e["type"] == "sources"), [])
    verif = next((e for e in events if e["type"] == "verification"), {})
    exp = case.get("attendu") or {}
    low = text.lower()
    checks = {}
    if exp.get("contient"):
        checks["contenu"] = all(x.lower() in low for x in exp["contient"])
    if exp.get("exclut"):
        checks["exclusions"] = not any(x.lower() in low for x in exp["exclut"])
    if exp.get("outils"):
        checks["outils"] = all(t in tools_used for t in exp["outils"])
    if exp.get("sources"):
        titles = " ".join(s.get("titre", "") for s in sources).lower()
        checks["sources"] = all(s.lower() in titles for s in exp["sources"])
    if exp.get("verification", True):
        checks["verification"] = verif.get("statut") == "verifie"
    checks["sans_erreur"] = not any(e["type"] == "error" for e in events)
    score = sum(checks.values()) / len(checks)
    return {"id": case["id"], "assistant": case.get("assistant") or (spec or {}).get("id"), "question": case["question"], "score": round(score, 3),
            "criteres": checks, "outils": tools_used, "sources": [s.get("titre") for s in sources],
            "verification": verif.get("statut"), "chiffres_non_verifies": verif.get("chiffres_non_verifies", []),
            "latence_ms": int((time.time() - t0) * 1000), "extrait": text[:400], "texte": text[:4000]}


async def run_suite(runner, store, run_id, user, modele=None):
    """Joue le jeu d'évaluation. modele : {alias, nom} d'un modèle candidat (comparaison) ; sinon modèle en service."""
    from .llm import MODELE
    cases, path = load_suite()
    results = []
    p = settings.platform().get("plan") or {}
    alias, nom = (modele or {}).get("alias") or settings.CHAT_MODEL, (modele or {}).get("nom") or p.get("chat_model") or settings.CHAT_MODEL
    jeton = MODELE.set(alias if modele else None)
    await store.update_eval_run(run_id, modele=nom, alias=alias, jeu_banque=path == str(BANK_SUITE))
    # régression : comparée au passage précédent du MÊME modèle
    prev = next((r for r in await store.list_eval_runs(50) if r.get("statut") == "termine" and r["id"] != run_id
                 and r.get("modele") in (None, nom)), None)
    before = {x["id"]: x["score"] for x in (prev or {}).get("resultats") or []}
    try:
        for c in cases:
            r = await run_case(runner, c, user)
            r["score_precedent"] = before.get(r["id"])  # régression : score en baisse par rapport au passage précédent
            r["regression"] = r["score_precedent"] is not None and r["score"] < r["score_precedent"]
            results.append(r)
            await store.update_eval_run(run_id, statut="en_cours", progression=len(results), total=len(cases))
        score = sum(r["score"] for r in results) / max(len(results), 1)
        await store.update_eval_run(run_id, statut="termine", score=round(score, 3), resultats=results,
                                    progression=len(results), total=len(cases), jeu=path,
                                    latence_moyenne_ms=int(sum(r.get("latence_ms") or 0 for r in results) / max(len(results), 1)))
    except Exception as e:
        await store.update_eval_run(run_id, statut="erreur", erreur=str(e)[:300], resultats=results)
    finally:
        MODELE.reset(jeton)


def verdict_modeles(runs, modele_en_service, seuil=None):
    """Dernière évaluation TERMINÉE de chaque modèle, et verdict pour le modèle en service.
    Le seuil est fixé par la banque (sobriete.qualite_min) : SOVRA n'en invente pas."""
    par = {}
    for r in runs:  # du plus récent au plus ancien
        if r.get("statut") == "termine" and r.get("modele") and r["modele"] not in par:
            par[r["modele"]] = {k: r.get(k) for k in ("id", "modele", "alias", "score", "total", "latence_moyenne_ms",
                                                       "jeu", "jeu_banque", "created_at")}
    cur = par.get(modele_en_service)
    if not cur:
        v = "non_evalue"
    elif not cur.get("jeu_banque"):
        v = "jeu_de_reference"  # évalué, mais sur le jeu SOVRA et non sur les questions de la banque
    elif seuil is None:
        v = "sans_seuil"
    else:
        v = "conforme" if cur["score"] >= float(seuil) else "sous_le_seuil"
    return {"modele_en_service": modele_en_service, "verdict": v, "seuil": seuil,
            "modeles": sorted(par.values(), key=lambda x: -(x["score"] or 0))}


JUGE_CITATIONS = ("Tu contrôles des citations. Pour chaque paire, dis si l'EXTRAIT étaye la PHRASE (même sens), ne "
                  "l'étaye pas (sujet différent, information absente) ou la contredit (négation, chiffre ou règle "
                  "inverse). Réponds uniquement par un tableau JSON de verdicts, dans l'ordre : "
                  "[\"etaye\"|\"non_etaye\"|\"contredit\", …].\n\n{paires}")


async def judge_citations(llm, answer, sources):
    """Avis du modèle (production) : chaque phrase citée est-elle réellement étayée par SON extrait ?"""
    pairs = []
    for ph in _phrases(answer):
        ns = [int(n) for n in CITE_RE.findall(ph)]
        if ns and any(n in sources for n in ns):
            pairs.append((ph, ns, " / ".join(sources[n][:600] for n in ns if n in sources)))
    if not pairs:
        return []
    txt = "\n\n".join(f"{i + 1}. PHRASE : {p}\n   EXTRAIT : {e}" for i, (p, _, e) in enumerate(pairs[:6]))
    try:
        r = await llm.complete([{"role": "user", "content": JUGE_CITATIONS.replace("{paires}", txt)}], max_tokens=120,
                               task="controle")
        verdicts = json.loads(re.search(r"\[.*\]", r or "", re.S).group(0))
    except Exception:
        return []  # pas d'avis : on n'invente pas de verdict
    return [{"citations": ns, "phrase": p[:200], "avis": v} for (p, ns, _), v in zip(pairs, verdicts)
            if v in ("non_etaye", "contredit")]


async def measure_judge(llm, cases):
    rows = []
    for c in cases:
        src = {int(k): v for k, v in (c.get("sources") or {}).items()}
        v = verify(c["reponse"], list(src.values()) + (c.get("outils") or []), len(src), src)
        if v["statut"] == "verifie" and src and await judge_citations(llm, c["reponse"], src):
            v["statut"] = "a_verifier"
        rows.append({"id": c["id"], "attendu": c["attendu"], "obtenu": v["statut"]})
    bad = [r for r in rows if r["attendu"] != "verifie"]
    good = [r for r in rows if r["attendu"] == "verifie"]
    return {"cas": len(rows), "exactitude": round(sum(r["attendu"] == r["obtenu"] for r in rows) / max(len(rows), 1), 3),
            "rappel_defauts": round(sum(r["obtenu"] != "verifie" for r in bad) / max(len(bad), 1), 3),
            "fausses_alertes": sum(r["obtenu"] != "verifie" for r in good),
            "erreurs": [r for r in rows if r["attendu"] != r["obtenu"]]}


def corpus(name):
    return yaml.safe_load((Path(__file__).parent / "evals" / f"{name}.yaml").read_text())["cas"]
