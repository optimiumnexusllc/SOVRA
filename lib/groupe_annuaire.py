#!/usr/bin/env python3
"""SOVRA — groupe multi-filiales : recette de l'annuaire et clés de fédération.

  sovra groupe annuaire [identifiant]     rattachement réel des collaborateurs (lecture seule de Keycloak)
  sovra groupe annuaire --ldap [--comparer]
                                          même recette lue DIRECTEMENT dans Active Directory / LDAP (groupes
                                          imbriqués compris) ; --comparer : écarts avec ce que Keycloak en a importé
  sovra groupe annuaire --ldap --diagnostic
                                          limites RÉELLES de l'annuaire de la banque (taille de page, valeurs par
                                          attribut, règle des groupes imbriqués, niveau fonctionnel) lues dans AD
  sovra groupe annuaire --keycloak-verifier
                                          configuration LDAP de Keycloak telle qu'il l'applique (lecture seule) :
                                          stratégie de groupes, pagination, mode lecture seule, liaison
  sovra groupe sonde                      recette du réseau entre pays (TLS, certificat, signature, horloge)
  sovra groupe sonde --recette [--echanges N]
                                          campagne sur le vrai réseau : latence médiane et 95e centile, échecs,
                                          échelle de tailles (trou noir MTU), débit ; procès-verbal journalisé
  sovra groupe cle-federation <filiale>   clé partagée avec l'instance nationale d'une filiale (à recopier)

« annuaire » interroge Keycloak avec le compte de service en LECTURE SEULE « sovra-annuaire » (view-users,
query-users) : pour un collaborateur, ses groupes (y compris ceux importés d'Active Directory) et le périmètre que
SOVRA en déduit, règle par règle ; sans identifiant, tout l'annuaire : volumes par filiale, comptes SANS
rattachement (aucun accès aux données), groupes qui ne correspondent à aucune filiale, comptes rattachés à
plusieurs filiales. Rapport : data/groupe-annuaire-<date>.json. Aucune écriture dans l'annuaire.
"""
import json
import os
import sys
import time
from pathlib import Path

HOME = Path(os.environ.get("SOVRA_HOME", Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(HOME / "lib"))
import ops  # noqa: E402


def expliquer(groupes, correspondance, filiales, zones):
    """Même règle que SOVRA Core (app/groupe.py) — test de parité dans tests/test_groupe_annuaire.py."""
    corr = {str(k).lower(): v for k, v in (correspondance or {}).items()}
    out = []
    for brut in groupes:
        g = str(brut).strip("/")
        nom = g.rsplit("/", 1)[-1]
        if g == "Groupe":
            j, r = "*", "groupe Keycloak /Groupe"
        elif g.startswith("Filiales/"):
            j, r = g.split("/", 1)[1].lower(), "groupe Keycloak /Filiales/…"
        elif g.startswith("Regulateurs/"):
            j, r = "@" + g.split("/", 1)[1].lower(), "groupe Keycloak /Regulateurs/…"
        elif nom.lower() in corr:
            j, r = str(corr[nom.lower()]), "correspondance_annuaire"
        else:
            j, r = None, "sans effet sur le périmètre"
        out.append((brut, j, r))
    return out


def perimetre(jetons, filiales):
    per = set()
    for j in jetons:
        if j == "*":
            per |= set(filiales)
        elif j.startswith("@"):
            per |= {f for f, v in filiales.items() if v.get("zone") == j[1:]}
        elif j in filiales:
            per.add(j)
    return sorted(per)


def analyser(utilisateurs, correspondance, filiales):
    """utilisateurs : [{identifiant, groupes:[chemins]}] → rapport de recette (fonction pure, testée)."""
    zones = {v.get("zone") for v in filiales.values()}
    rep = {"comptes": len(utilisateurs), "par_filiale": {f: 0 for f in filiales}, "sans_rattachement": [],
           "plusieurs_filiales": [], "groupes_inconnus": {}, "jetons_invalides": {}}
    for u in utilisateurs:
        lignes = expliquer(u["groupes"], correspondance, filiales, zones)
        jetons = [j for _, j, _ in lignes if j]
        for g, j, r in lignes:
            if j and j != "*" and (j[1:] not in zones if j.startswith("@") else j not in filiales):
                rep["jetons_invalides"][g] = j
        per = perimetre(jetons, filiales)
        for f in per:
            rep["par_filiale"][f] += 1
        directes = [j for j in jetons if j in filiales]
        if not per:
            rep["sans_rattachement"].append(u["identifiant"])
        if len(set(directes)) > 1:
            rep["plusieurs_filiales"].append({"identifiant": u["identifiant"], "filiales": sorted(set(directes))})
        for g, j, _ in lignes:
            if j is None:
                rep["groupes_inconnus"][g] = rep["groupes_inconnus"].get(g, 0) + 1
    return rep


EN_CHAINE = "1.2.840.113556.1.4.1941"  # LDAP_MATCHING_RULE_IN_CHAIN (Active Directory)


def _paged(conn, base, filtre, attrs, page=500):
    """Recherche PAGINÉE (AD : 1000 résultats au plus par réponse) ; les attributs à plage (member;range=…, AD :
    1500 valeurs au plus) sont recollés par le client (auto_range)."""
    from ldap3 import SUBTREE
    out = []
    for e in conn.extend.standard.paged_search(base, filtre, SUBTREE, attributes=attrs, paged_size=page, generator=True):
        if e.get("type") == "searchResEntry":
            out.append(e)
    if conn.result and conn.result.get("result") not in (0, None):
        raise SystemExit(f"Annuaire : recherche incomplète ({conn.result.get('description')}) sous {base}")
    return out


def _val(e, a):
    v = (e.get("attributes") or {}).get(a)
    return (v[0] if isinstance(v, list) and v else v) if v is not None else None


def lire_ldap(conn, utilisateurs_dn, groupes_dn, attr_id="sAMAccountName", filtre_utilisateurs="", mode="generique",
              correspondance=None, page=500):
    """Lecture SEULE de l'annuaire : utilisateurs et groupes, appartenances IMBRIQUÉES résolues (un utilisateur
    membre de « GG-Agence-Abidjan », elle-même membre de « GG-SOVRA-CI », est rattaché à CI). Groupes rendus sous
    forme « /<cn> », comme Keycloak les importe. → [{identifiant, dn, groupes}]

    mode « ad » : pour chaque groupe de la correspondance, le SERVEUR calcule l'appartenance transitive (règle
    1.2.840.113556.1.4.1941) — quelques requêtes paginées, quelle que soit la taille de l'annuaire.
    mode « generique » (OpenLDAP…) : groupes et membres lus en pages, imbrication résolue par le client."""
    fu = f"(&(|(objectClass=person)(objectClass=inetOrgPerson)(objectClass=user)){filtre_utilisateurs})"
    users = {}
    for e in _paged(conn, utilisateurs_dn, fu, [attr_id], page):
        ident = _val(e, attr_id)
        if ident:
            users[e["dn"].lower()] = {"identifiant": str(ident), "dn": e["dn"], "groupes": set()}
    if mode == "ad":
        for cn in (correspondance or {}):
            gs = _paged(conn, groupes_dn, f"(&(objectClass=group)(cn={cn}))", ["cn"], page) or \
                _paged(conn, groupes_dn, f"(cn={cn})", ["cn"], page)
            for g in gs:
                for e in _paged(conn, utilisateurs_dn, f"(&(objectClass=person)(memberOf:{EN_CHAINE}:={g['dn']}))",
                                [attr_id], page):
                    if e["dn"].lower() in users:
                        users[e["dn"].lower()]["groupes"].add("/" + str(_val(g, "cn") or cn))
    else:
        membres, noms = {}, {}
        for e in _paged(conn, groupes_dn, "(|(objectClass=group)(objectClass=groupOfNames)(objectClass=groupOfUniqueNames))",
                        ["cn", "member", "uniqueMember"], page):
            dn = e["dn"].lower()
            noms[dn] = str(_val(e, "cn"))
            vals = []
            for a in ("member", "uniqueMember"):
                v = (e.get("attributes") or {}).get(a) or []
                vals += [str(x).lower() for x in (v if isinstance(v, list) else [v]) if x]
            membres[dn] = vals
        parents = {}
        for g, ms in membres.items():
            for m in ms:
                parents.setdefault(m, set()).add(g)
        for dn, u in users.items():
            vus, pile = set(), list(parents.get(dn, ()))
            while pile:
                g = pile.pop()
                if g not in vus:
                    vus.add(g)
                    pile += list(parents.get(g, ()))
            u["groupes"] = {"/" + noms[g] for g in vus if g in noms}
    return [{**u, "groupes": sorted(u["groupes"])} for u in users.values()]


POLITIQUE_AD = "CN=Default Query Policy,CN=Query-Policies,CN=Directory Service,CN=Windows NT,CN=Services,"
CAP_AD = "1.2.840.113556.1.4.800"   # LDAP_CAP_ACTIVE_DIRECTORY_OID
PAGINATION = "1.2.840.113556.1.4.319"
NIVEAUX_AD = {"0": "2000", "1": "2003 interim", "2": "2003", "3": "2008", "4": "2008 R2", "5": "2012",
              "6": "2012 R2", "7": "2016", "10": "2025"}


def diagnostic_ad(conn):
    """Limites RÉELLES de l'annuaire (la banque a pu modifier les valeurs par défaut) : RootDSE (contrôles,
    capacités, niveau fonctionnel) et lDAPAdminLimits de la politique de requêtes par défaut. Lecture seule."""
    conn.search("", "(objectClass=*)", search_scope="BASE",
                attributes=["supportedControl", "supportedCapabilities", "domainFunctionality",
                            "configurationNamingContext", "defaultNamingContext", "supportedLDAPVersion"])
    r = next((x for x in conn.response or [] if x.get("type") == "searchResEntry"), None)
    out = {"active_directory": False, "pagination": False, "limites": {}, "alertes": [], "page_conseillee": 500}
    if r is None:
        out["alertes"].append("RootDSE illisible : droits du compte de service ?")
        return out
    controles = [str(x) for x in _val_liste(r, "supportedControl")]
    out["active_directory"] = CAP_AD in [str(x) for x in _val_liste(r, "supportedCapabilities")]
    out["pagination"] = PAGINATION in controles
    niv = str(_val(r, "domainFunctionality") or "")
    out["niveau_fonctionnel"] = NIVEAUX_AD.get(niv, niv or None)
    conf = str(_val(r, "configurationNamingContext") or "")
    if conf:
        conn.search(POLITIQUE_AD + conf, "(objectClass=*)", search_scope="BASE", attributes=["lDAPAdminLimits"])
        pol = next((x for x in conn.response or [] if x.get("type") == "searchResEntry"), None)
        for v in (_val_liste(pol, "lDAPAdminLimits") if pol else []):
            k, _, n = str(v).partition("=")
            if n.strip().isdigit():
                out["limites"][k.strip()] = int(n)
    lim = out["limites"]
    mp, mv = lim.get("MaxPageSize"), lim.get("MaxValRange")
    if not out["pagination"]:
        out["alertes"].append("contrôle de pagination absent : lecture complète impossible au-delà de la taille de page")
    if mp is None:
        out["alertes"].append("lDAPAdminLimits illisible : limites par défaut supposées (1 000 résultats, 1 500 valeurs)")
        mp = 1000
    elif mp != 1000:
        out["alertes"].append(f"MaxPageSize modifié par la banque : {mp} (défaut 1 000) — taille de page alignée")
    if mv is not None and mv != 1500:
        out["alertes"].append(f"MaxValRange modifié : {mv} (défaut 1 500) — lecture par plages adaptée automatiquement")
    out["page_conseillee"] = max(1, min(500, mp))
    if out["active_directory"] and niv.isdigit() and int(niv) < 3:
        out["alertes"].append("niveau fonctionnel antérieur à 2008 : la règle des groupes imbriqués existe (2003 SP2+) "
                              "mais ses performances sont faibles sur de grands annuaires")
    if not out["active_directory"]:
        out["alertes"].append("annuaire non AD : règle des groupes imbriqués indisponible — mode générique (fermeture "
                              "calculée par SOVRA, groups.type: other dans sovra.yaml)")
    return out


def _val_liste(e, a):
    v = (e.get("attributes") or {}).get(a)
    return list(v) if isinstance(v, (list, tuple)) else ([] if v in (None, "") else [v])


def verifier_keycloak(kc, adm, h, type_annuaire="ad"):
    """Configuration LDAP que Keycloak APPLIQUE réellement (lecture de ses composants, aucune écriture), comparée à
    ce que SOVRA attend : lecture seule, pagination, stratégie récursive des groupes pour AD, synchro périodique."""
    comps = kc.call("GET", f"{adm}/components?type=org.keycloak.storage.UserStorageProvider", headers=h) or []
    ldaps = [c for c in comps if c.get("providerId") == "ldap"]
    out = {"fournisseurs_ldap": len(ldaps), "constats": [], "conforme": True}

    def ko(m):
        out["constats"].append("✘ " + m)
        out["conforme"] = False

    if not ldaps:
        ko("aucune fédération LDAP dans Keycloak : « sovra apply » avec aegis.ldap.actif")
        return out
    c = ldaps[0]
    cfg = {k: (v[0] if isinstance(v, list) and v else v) for k, v in (c.get("config") or {}).items()}
    out["fournisseur"] = c.get("name")
    (out["constats"].append("✔ lecture seule") if cfg.get("editMode") == "READ_ONLY"
     else ko(f"editMode={cfg.get('editMode')} : Keycloak pourrait écrire dans l'annuaire"))
    (out["constats"].append("✔ pagination") if str(cfg.get("pagination")).lower() == "true"
     else ko("pagination désactivée : annuaire tronqué à la taille de page d'AD"))
    if str(cfg.get("periodicChangedUsersSync") or cfg.get("changedSyncPeriod", "-1")) in ("-1", "", "None"):
        out["constats"].append("◐ pas de synchronisation périodique des changements (comptes partis gardés jusqu'à la synchro complète)")
    mappers = kc.call("GET", f"{adm}/components?parent={c['id']}&type=org.keycloak.storage.ldap.mappers.LDAPStorageMapper",
                      headers=h) or []
    grp = [m for m in mappers if m.get("providerId") == "group-ldap-mapper"]
    if not grp:
        ko("pas de correspondance des groupes : aucun rattachement de filiale ne sera importé")
    else:
        gc = {k: (v[0] if isinstance(v, list) and v else v) for k, v in (grp[0].get("config") or {}).items()}
        strat = gc.get("user.roles.retrieve.strategy")
        attendu = "LOAD_GROUPS_BY_MEMBER_ATTRIBUTE_RECURSIVELY" if type_annuaire == "ad" else "LOAD_GROUPS_BY_MEMBER_ATTRIBUTE"
        (out["constats"].append(f"✔ stratégie des groupes : {strat}") if strat == attendu
         else ko(f"stratégie des groupes {strat} (attendu {attendu}) : groupes imbriqués d'AD ignorés"))
        (out["constats"].append("✔ groupes en lecture seule") if gc.get("mode") == "READ_ONLY"
         else ko(f"groupes en mode {gc.get('mode')}"))
    return out


def comparer(annuaire, keycloak_vus, correspondance, filiales):
    """Écarts de périmètre entre l'annuaire (source) et Keycloak (ce que SOVRA voit dans les jetons)."""
    zones = {v.get("zone") for v in filiales.values()}
    per = lambda gs: perimetre([j for _, j, _ in expliquer(gs, correspondance, filiales, zones) if j], filiales)  # noqa: E731
    kc = {u["identifiant"].lower(): u for u in keycloak_vus}
    ecarts, absents = [], []
    for u in annuaire:
        k = kc.get(u["identifiant"].lower())
        a = per(u["groupes"])
        if k is None:
            if a:
                absents.append(u["identifiant"])  # rattaché dans l'annuaire, jamais importé (synchronisation)
            continue
        b = per(k["groupes"])
        if a != b:
            ecarts.append({"identifiant": u["identifiant"], "annuaire": a, "keycloak": b})
    return {"ecarts": ecarts, "non_importes": absents}


def connexion_ldap(ld, mot_de_passe):
    from ldap3 import Connection, Server, Tls
    import ssl
    tls = Tls(validate=ssl.CERT_REQUIRED, ca_certs_file=ld.get("ca") or None) if ld.get("url", "").startswith("ldaps") \
        or ld.get("start_tls") else None
    c = Connection(Server(ld["url"], use_ssl=ld["url"].startswith("ldaps"), tls=tls, connect_timeout=10),
                   user=ld["bind_dn"], password=mot_de_passe, read_only=True, auto_bind=False, receive_timeout=60,
                   auto_range=True)  # AD : membres d'un grand groupe rendus par tranches de 1500
    if ld.get("start_tls"):
        c.open()
        c.start_tls()
    if not c.bind():
        raise SystemExit(f"Annuaire : liaison refusée ({c.result.get('description')})")
    return c


def keycloak(env):
    dom, port = env.get("SOVRA_DOMAIN", "localhost"), env.get("SOVRA_HTTPS_PORT", "443")
    kc = ops.Api(f"https://auth.{dom}:{port}", resolve_ip="127.0.0.1", cafile=str(HOME / "generated/certs/ca.crt"))
    realm = env.get("SOVRA_REALM", "sovra")
    tok = kc.call("POST", f"/realms/{realm}/protocol/openid-connect/token", form={
        "grant_type": "client_credentials", "client_id": "sovra-annuaire", "client_secret": env["OIDC_ANNUAIRE_SECRET"]})
    return kc, f"/admin/realms/{realm}", {"Authorization": f"Bearer {tok['access_token']}"}


def lire_utilisateurs(kc, adm, h, identifiant=None, page=200):
    out, first = [], 0
    while True:
        q = f"{adm}/users?briefRepresentation=true&max={page}&first={first}" + (
            f"&username={identifiant}&exact=true" if identifiant else "")
        lot = kc.call("GET", q, headers=h)
        for u in lot:
            gs = kc.call("GET", f"{adm}/users/{u['id']}/groups?briefRepresentation=false", headers=h)
            out.append({"identifiant": u["username"], "groupes": [g.get("path") or g["name"] for g in gs]})
        if identifiant or len(lot) < page:
            return out
        first += page


def main(argv):
    if not argv or argv[0] not in ("annuaire", "cle-federation", "sonde"):
        print(__doc__)
        return 0 if argv and argv[0] in ("-h", "--help") else 2
    import yaml
    cfg = yaml.safe_load((HOME / "sovra.yaml").read_text()) or {}
    g = cfg.get("groupe") or {}
    if not g.get("actif"):
        print("Groupe multi-filiales non activé (groupe.actif dans sovra.yaml).")
        return 2
    fl = g.get("filiales") or {}
    if argv[0] == "cle-federation":
        f = argv[1] if len(argv) > 1 else ""
        p = HOME / "generated/secrets/filiales" / f"{f}.federation"
        if f not in fl or not (fl[f] or {}).get("instance"):
            print(f"Filiale « {f} » sans instance nationale déclarée (groupe.filiales.{f}.instance).")
            return 2
        if not p.exists():
            print("Clé absente : lancez « sovra apply » sur l'instance centrale.")
            return 2
        print(f"Clé de fédération de {f} : {p}\n"
              f"Recopiez ce fichier, par un canal sûr, dans generated/secrets/filiales/{f}.federation de l'instance "
              f"nationale (droits 0600), puis « sovra apply » sur celle-ci (groupe.instance_locale: {f}).")
        return 0
    env = ops.read_env(HOME / ".env")
    corr = g.get("correspondance_annuaire") or {}
    if argv[0] == "sonde":
        dom, port = env.get("SOVRA_DOMAIN", "localhost"), env.get("SOVRA_HTTPS_PORT", "443")
        core = ops.Api(f"https://{dom}:{port}", resolve_ip="127.0.0.1", cafile=str(HOME / "generated/certs/ca.crt"),
                       headers={"Authorization": f"Bearer {env.get('CORE_API_KEY', '')}"}, timeout=1800)
        if "--recette" in argv:
            n = int(argv[argv.index("--echanges") + 1]) if "--echanges" in argv else 20
            pv = core.call("POST", f"/api/groupe/federation/recette?echanges={n}")
            return afficher_recette(pv)
        res = core.call("GET", "/api/groupe/federation/sonde").get("instances", {})
        ko = 0
        for f, r in res.items():
            bon = r.get("tls") == "ok" and r.get("signature") == "ok" and not r.get("alerte")
            ko += not bon
            print(f"  {'✔' if bon else '✘'} {f} {r.get('url')} : TLS {r.get('tls')} {r.get('protocole', '')} · certificat "
                  f"{r.get('certificat_jours_restants', '—')} j · signature {r.get('signature')} · latence "
                  f"{r.get('latence_ms', '—')} ms · horloge {r.get('decalage_horloge_s', '—')} s"
                  + (f"\n      {r.get('erreur_tls') or r.get('erreur') or r.get('alerte')}" if not bon else ""))
        if not res:
            print("  Aucune instance nationale déclarée.")
        return 1 if ko else 0
    if "--keycloak-verifier" in argv:
        kc, adm, h = keycloak(env)
        v = verifier_keycloak(kc, adm, h, ((cfg.get("aegis") or {}).get("ldap") or {}).get("type", "ad"))
        print(f"  Keycloak — fournisseur LDAP « {v.get('fournisseur', '—')} »")
        for c in v["constats"]:
            print(f"    {c}")
        return 0 if v["conforme"] else 1
    if "--ldap" in argv:
        ld = (cfg.get("aegis") or {}).get("ldap") or {}
        if not ld.get("url"):
            print("aegis.ldap non configuré dans sovra.yaml.")
            return 2
        sec = HOME / ((cfg.get("connecteurs") or {}).get("secrets", "connecteurs.secrets.env"))
        pwd = (ops.read_env(sec) if sec.exists() else {}).get(ld.get("bind_mot_de_passe_env", "LDAP_BIND_PASSWORD"), "")
        conn = connexion_ldap(ld, pwd)
        diag = diagnostic_ad(conn)  # limites réelles de CET annuaire : la taille de page s'y adapte
        if "--diagnostic" in argv:
            print(f"  Active Directory : {'oui' if diag['active_directory'] else 'non'} · niveau fonctionnel "
                  f"{diag.get('niveau_fonctionnel') or '—'} · pagination {'oui' if diag['pagination'] else 'NON'}")
            print("  Limites : " + (", ".join(f"{k}={v}" for k, v in sorted(diag["limites"].items())) or "illisibles"))
            for a in diag["alertes"]:
                print(f"  ⚠ {a}")
            return 1 if not diag["pagination"] else 0
        users = lire_ldap(conn, ld["utilisateurs_dn"], ld["groupes_dn"],
                          ld.get("attribut_identifiant", "sAMAccountName"), ld.get("filtre_utilisateurs", ""),
                          mode="ad" if ld.get("type", "ad") == "ad" and diag["active_directory"] else "generique",
                          correspondance=corr, page=diag["page_conseillee"])
        rep = analyser(users, corr, fl)
        rep["source"] = "annuaire LDAP (lecture directe)"
        rep["diagnostic_annuaire"] = diag
        if "--comparer" in argv:
            kc, adm, h = keycloak(env)
            rep["comparaison_keycloak"] = comparer(users, lire_utilisateurs(kc, adm, h), corr, fl)
        return _rapport(rep)
    kc, adm, h = keycloak(env)
    ident = argv[1] if len(argv) > 1 and not argv[1].startswith("-") else None
    users = lire_utilisateurs(kc, adm, h, ident)
    if ident:
        if not users:
            print(f"Aucun compte « {ident} » dans l'annuaire.")
            return 2
        u = users[0]
        lignes = expliquer(u["groupes"], corr, fl, {v.get("zone") for v in fl.values()})
        for grp, j, r in lignes:
            print(f"  {grp:40} → {j or '—':8} ({r})")
        per = perimetre([j for _, j, _ in lignes if j], fl)
        print(f"\n  Périmètre : {', '.join(per) or 'AUCUN — pas d accès aux données'}")
        return 0 if per else 1
    rep = analyser(users, corr, fl)
    rep["source"] = "Keycloak"
    return _rapport(rep)


def afficher_recette(pv):
    for f, r in (pv.get("instances") or {}).items():
        print(f"  {'✔' if r.get('conforme') else '✘'} {f} {r.get('url')} — {r.get('echanges')} échanges : médiane "
              f"{r.get('latence_mediane_ms', '—')} ms · 95e centile {r.get('latence_p95_ms', '—')} ms · échecs "
              f"{r.get('taux_echec', 0):.0%}")
        for p in r.get("paliers", []):
            print(f"      {p['octets']:>9} o : " + (f"ok {p['duree_ms']} ms · {p.get('debit_kbit_s')} kbit/s" if p["ok"]
                                                   else f"ÉCHEC {p.get('erreur', 'empreinte incohérente')[:80]}"))
        for d in r.get("diagnostic", []):
            print(f"      → {d}")
    if not pv.get("instances"):
        print("  Aucune instance nationale déclarée.")
    print(f"  Procès-verbal du {pv.get('date')} (journal d'audit : federation.recette)")
    return 0 if pv.get("conforme") else 1


def _rapport(rep):
    p = HOME / "data" / f"groupe-annuaire-{time.strftime('%Y%m%d-%H%M%S')}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(rep, indent=2, ensure_ascii=False))
    print(f"  {rep['comptes']} comptes · " + " · ".join(f"{f} {n}" for f, n in rep["par_filiale"].items()))
    print(f"  Sans rattachement (aucun accès) : {len(rep['sans_rattachement'])}")
    print(f"  Rattachés à plusieurs filiales : {len(rep['plusieurs_filiales'])}")
    if rep["jetons_invalides"]:
        print("  ✘ Correspondances vers une filiale ou une zone inconnue : " + ", ".join(rep["jetons_invalides"]))
    cmp_ = rep.get("comparaison_keycloak")
    if cmp_:
        print(f"  Écarts annuaire ↔ Keycloak : {len(cmp_['ecarts'])} · rattachés mais non importés : {len(cmp_['non_importes'])}")
    print(f"  Source : {rep.get('source')} · rapport : {p}")
    return 1 if rep["jetons_invalides"] or (cmp_ and (cmp_["ecarts"] or cmp_["non_importes"])) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
