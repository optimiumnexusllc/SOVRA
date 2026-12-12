"""SOVRA Core — serveur MCP (Model Context Protocol, transport « Streamable HTTP », réponses JSON).

Expose aux agents externes (postes de travail, outils internes) les outils SOVRA et les assistants, avec les
MÊMES contrôles que la console : authentification (jeton SSO ou clé de service), habilitations par rôle,
connecteurs en lecture seule, actions engageantes limitées à une PROPOSITION soumise aux quatre yeux,
et trace d'audit de chaque appel.
"""
import json
import time

from . import agents, audit, groupe, settings, tools
from .store import new_id

PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
READ_ONLY = {"rechercher_documents", "simuler_pret", "verifier_iban", "scorer_transaction", "scorer_credit", "requete_sql",
             "decrire_donnees", "interroger_systeme"}
ROLE_TOOLS = {  # outils ouverts à chaque rôle via MCP (les capacités systèmes restent filtrées par NEXUS)
    "sovra-user": {"rechercher_documents", "simuler_pret", "verifier_iban"},
    "conseiller": {"rechercher_documents", "simuler_pret", "scorer_credit", "verifier_iban", "interroger_systeme"},
    "analyste-risque": {"rechercher_documents", "simuler_pret", "scorer_credit", "interroger_systeme", "requete_sql",
                        "decrire_donnees", "proposer_action"},
    "conformite": {"rechercher_documents", "scorer_transaction", "verifier_iban", "interroger_systeme", "proposer_action"},
    "data-scientist": {"requete_sql", "decrire_donnees", "rechercher_documents"},
}


def tools_for(roles):
    names = set(tools.SCHEMAS) if "sovra-admin" in roles else set().union(*(ROLE_TOOLS.get(r, set()) for r in roles))
    names = {n for n in names if not n.startswith("mcp_")}  # les outils de serveurs tiers ne sont pas ré-exposés
    return [n for n in agents.usable_tools(sorted(names), roles)]


def _tool_defs(user):
    caps = tools.REGISTRY.capabilities(user["roles"], groupe.filiale_de(user)) if tools.REGISTRY else {}
    out = []
    for t in tools.openai_tools(tools_for(user["roles"]), caps):
        f = t["function"]
        out.append({"name": f["name"], "description": f["description"], "inputSchema": f["parameters"],
                    "annotations": {"readOnlyHint": f["name"] in READ_ONLY, "destructiveHint": False,
                                    "openWorldHint": f["name"] == "interroger_systeme"}})
    assistants = agents.available(user["roles"])
    if assistants:
        out.append({"name": "demander_assistant",
                    "description": "Pose une question à un assistant bancaire SOVRA (réponse sourcée et vérifiée). "
                                   "Assistants : " + "; ".join(f"{a['id']} ({a['name']})" for a in assistants),
                    "inputSchema": {"type": "object", "properties": {
                        "assistant": {"type": "string", "enum": [a["id"] for a in assistants]},
                        "question": {"type": "string"}}, "required": ["assistant", "question"]},
                    "annotations": {"readOnlyHint": False, "destructiveHint": False}})
    return out


def _err(rid, code, msg):
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": msg}}


async def handle(msg, user, state):
    """Traite un message JSON-RPC. Renvoie la réponse, ou None pour une notification."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
        return _err(msg.get("id") if isinstance(msg, dict) else None, -32600, "Requête JSON-RPC invalide")
    rid, method, params = msg.get("id"), msg["method"], msg.get("params") or {}
    if "id" not in msg:  # notification (ex. notifications/initialized) : pas de réponse
        return None
    if method == "initialize":
        v = params.get("protocolVersion")
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "protocolVersion": v if v in PROTOCOLS else PROTOCOLS[0],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": f"{settings.BRAND.lower()}-core", "title": f"{settings.BRAND} — outils bancaires",
                           "version": settings.VERSION},
            "instructions": "Outils bancaires en lecture seule. Toute action engageante passe par "
                            "'proposer_action' et reste soumise à validation humaine (quatre yeux)."}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": rid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": _tool_defs(user)}}
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        if not isinstance(args, dict):
            return _err(rid, -32602, "arguments : objet attendu")
        allowed = {t["name"] for t in _tool_defs(user)}
        if name not in allowed:
            return _err(rid, -32602, f"Outil inconnu ou non autorisé pour votre profil : {name}")
        t0 = time.time()
        if name == "demander_assistant":
            res = await _ask(args, user, state)
        else:
            ctx = {"codex": state["codex"], "store": state["store"], "user": user, "assistant": "mcp",
                   "sources": [], "espaces": tools.espaces_for(user["roles"], user), "collection": None}
            res = await tools.execute(name, args, ctx)
        await audit.record("mcp.appel", user.get("name"), name, erreur=bool(res.get("erreur")),
                           empreinte_arguments=audit.fp(args), duree_ms=int((time.time() - t0) * 1000))
        try:
            await state["store"].put_object("trace", new_id("mcp_"), {
                "origine": "mcp", "assistant": name, "utilisateur": user.get("name"), "question": json.dumps(args)[:2000],
                "evenements": [{"type": "tool_call", "name": name, "arguments": args},
                               {"type": "tool_result", "name": name, "summary": _summary(name, res),
                                "duree_ms": int((time.time() - t0) * 1000)}]}, owner=user.get("sub"))
        except Exception:
            pass
        text = res["reponse"] if name == "demander_assistant" else json.dumps(res, ensure_ascii=False, default=str)
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "content": [{"type": "text", "text": text}], "structuredContent": res, "isError": bool(res.get("erreur"))}}
    return _err(rid, -32601, f"Méthode non prise en charge : {method}")


def _summary(name, res):
    if name == "demander_assistant":
        return f"{len(res.get('sources', []))} source(s) · {res.get('verification', 'n/d')}"
    try:
        return tools.summarize(name, res)
    except Exception:
        return "résultat"


async def _ask(args, user, state):
    out, sources, verif, err = [], [], None, None
    async for ev in state["runner"].run(args.get("assistant", ""), [{"role": "user", "content": args.get("question", "")}],
                                        user, origin="mcp"):
        if ev["type"] == "token":
            out.append(ev["text"])
        elif ev["type"] == "sources":
            sources = [{"n": s["n"], "titre": s.get("titre"), "section": s.get("section")} for s in ev["sources"]]
        elif ev["type"] == "verification":
            verif = ev.get("statut")
        elif ev["type"] == "error":
            err = ev["message"]
    res = {"assistant": args.get("assistant"), "reponse": "".join(out).strip() or (err or ""), "sources": sources,
           "verification": verif}
    if err:
        res["erreur"] = err
    return res
