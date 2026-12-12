"""Recette de l'annuaire contre un VRAI serveur LDAP (protocole LDAP v3 sur TCP) : liaison en lecture seule,
groupes imbriqués, comptes sans rattachement, rattachements multiples, correspondance inconnue, et comparaison
avec ce que Keycloak a importé (synchronisation en retard, groupes imbriqués non suivis)."""
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
ldap3 = pytest.importorskip("ldap3")
pytest.importorskip("ldaptor")
import groupe_annuaire as ga  # noqa: E402

FIL = {"ci": {"zone": "umoa"}, "sn": {"zone": "umoa"}, "cm": {"zone": "cemac"}}
CORR = {"GG-SOVRA-CI": "ci", "GG-SOVRA-CM": "cm", "GG-SOVRA-GROUPE": "*", "GG-SOVRA-XX": "xx"}
LD = {"url": "", "bind_dn": "cn=svc-sovra,ou=Utilisateurs,dc=banque,dc=test",
      "utilisateurs_dn": "ou=Utilisateurs,dc=banque,dc=test", "groupes_dn": "ou=Groupes,dc=banque,dc=test"}


@pytest.fixture(scope="module")
def annuaire():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    p = subprocess.Popen([sys.executable, str(ROOT / "tests/annuaire/serveur_ldap.py"), str(port),
                          str(ROOT / "tests/annuaire/banque.ldif")], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    yield {**LD, "url": f"ldap://127.0.0.1:{port}"}
    p.terminate()
    p.wait(timeout=10)


def test_liaison_refusee_avec_un_mauvais_mot_de_passe(annuaire):
    with pytest.raises(SystemExit, match="liaison refusée"):
        ga.connexion_ldap(annuaire, "faux")


def test_recette_directe_de_l_annuaire(annuaire):
    users = ga.lire_ldap(ga.connexion_ldap(annuaire, "lecture-seule"), annuaire["utilisateurs_dn"],
                         annuaire["groupes_dn"], "uid")
    par = {u["identifiant"]: u["groupes"] for u in users}
    assert "/GG-SOVRA-CI" in par["akone"] and "/GG-Agence-Plateau" in par["akone"]  # imbrication résolue
    rep = ga.analyser(users, CORR, FIL)
    assert rep["par_filiale"] == {"ci": 3, "sn": 1, "cm": 3}  # akone, mdouble, fdiop (groupe) / fdiop / pmbarga, mdouble, fdiop
    assert set(rep["sans_rattachement"]) == {"jnouveau", "svc-sovra"}
    assert rep["plusieurs_filiales"] == [{"identifiant": "mdouble", "filiales": ["ci", "cm"]}]
    assert rep["jetons_invalides"] == {"/GG-SOVRA-XX": "xx"}


def test_comparaison_avec_keycloak(annuaire):
    users = ga.lire_ldap(ga.connexion_ldap(annuaire, "lecture-seule"), annuaire["utilisateurs_dn"],
                         annuaire["groupes_dn"], "uid")
    keycloak = [  # ce que Keycloak a importé : groupe imbriqué non suivi pour akone, pmbarga jamais synchronisé
        {"identifiant": "akone", "groupes": ["/GG-Agence-Plateau"]},
        {"identifiant": "mdouble", "groupes": ["/GG-SOVRA-CI", "/GG-SOVRA-CM"]},
        {"identifiant": "fdiop", "groupes": ["/GG-SOVRA-GROUPE"]}]
    c = ga.comparer(users, keycloak, CORR, FIL)
    assert c["ecarts"] == [{"identifiant": "akone", "annuaire": ["ci"], "keycloak": []}]
    assert c["non_importes"] == ["pmbarga"]


# ── Grand annuaire aux limites d'Active Directory (pagination, plages de 1500 membres, règle en chaîne) ──
def _ldif_grand(n_ci=2000, n_agence=1200, n_cm=300, n_seuls=200):
    L = ["version: 1", "", "dn: dc=ad,dc=test", "objectClass: dcObject", "objectClass: organization", "dc: ad", "o: AD", "",
         "dn: ou=U,dc=ad,dc=test", "objectClass: organizationalUnit", "ou: U", "",
         "dn: ou=G,dc=ad,dc=test", "objectClass: organizationalUnit", "ou: G", "",
         "dn: cn=svc,ou=U,dc=ad,dc=test", "objectClass: person", "objectClass: inetOrgPerson", "cn: svc", "sn: s",
         "uid: svc", "userPassword: lecture", ""]
    groupes = {"ci": [], "ag": [], "cm": []}
    for nom, n in (("ci", n_ci), ("ag", n_agence), ("cm", n_cm), ("seul", n_seuls)):
        for i in range(n):
            dn = f"cn={nom}{i},ou=U,dc=ad,dc=test"
            L += [f"dn: {dn}", "objectClass: person", "objectClass: inetOrgPerson", f"cn: {nom}{i}", "sn: x", f"uid: {nom}{i}", ""]
            if nom in groupes:
                groupes[nom].append(dn)
    for cn, ms in (("GG-Agence-Abidjan", groupes["ag"]),
                   ("GG-SOVRA-CI", groupes["ci"] + ["cn=GG-Agence-Abidjan,ou=G,dc=ad,dc=test"]),
                   ("GG-SOVRA-CM", groupes["cm"])):
        L += [f"dn: cn={cn},ou=G,dc=ad,dc=test", "objectClass: groupOfNames", "objectClass: group", f"cn: {cn}"]
        L += [f"member: {m}" for m in ms] + [""]
    return "\n".join(L) + "\n"


@pytest.fixture(scope="module")
def grand_ad(tmp_path_factory):
    d = tmp_path_factory.mktemp("ad")
    (d / "ad.ldif").write_text(_ldif_grand())
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    p = subprocess.Popen([sys.executable, str(ROOT / "tests/annuaire/serveur_ldap.py"), str(port), str(d / "ad.ldif"), "ad"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    assert p.stdout.readline().strip() == "PRET"
    yield {"url": f"ldap://127.0.0.1:{port}", "bind_dn": "cn=svc,ou=U,dc=ad,dc=test",
           "utilisateurs_dn": "ou=U,dc=ad,dc=test", "groupes_dn": "ou=G,dc=ad,dc=test"}
    p.terminate()
    p.wait(timeout=10)


def test_lecture_naive_tronquee_par_ad(grand_ad):
    from ldap3 import SUBTREE
    c = ga.connexion_ldap(grand_ad, "lecture")
    c.search(grand_ad["utilisateurs_dn"], "(objectClass=person)", SUBTREE, attributes=["uid"])
    assert len(c.entries) == 1000 and c.result["result"] == 4  # sizeLimitExceeded : un outil naïf verrait 1000 comptes


def test_mode_ad_regle_en_chaine_et_pagination(grand_ad):
    corr = {"GG-SOVRA-CI": "ci", "GG-SOVRA-CM": "cm"}
    t0 = time.time()
    users = ga.lire_ldap(ga.connexion_ldap(grand_ad, "lecture"), grand_ad["utilisateurs_dn"], grand_ad["groupes_dn"],
                         "uid", mode="ad", correspondance=corr)
    assert len(users) == 3701  # tous les comptes, au-delà des 1000 d'une réponse AD
    rep = ga.analyser(users, corr, {"ci": {"zone": "umoa"}, "cm": {"zone": "cemac"}})
    assert rep["par_filiale"] == {"ci": 3200, "cm": 300}  # 2000 directs + 1200 via le groupe d'agence imbriqué
    assert len(rep["sans_rattachement"]) == 201 and time.time() - t0 < 120


def test_mode_generique_avec_plages_de_membres(grand_ad):
    corr = {"GG-SOVRA-CI": "ci", "GG-SOVRA-CM": "cm"}
    users = ga.lire_ldap(ga.connexion_ldap(grand_ad, "lecture"), grand_ad["utilisateurs_dn"], grand_ad["groupes_dn"],
                         "uid", mode="generique")
    rep = ga.analyser(users, corr, {"ci": {"zone": "umoa"}, "cm": {"zone": "cemac"}})
    assert rep["par_filiale"] == {"ci": 3200, "cm": 300}  # GG-SOVRA-CI a 2001 membres : relus par tranches de 1500


def test_keycloak_configure_pour_les_groupes_imbriques_d_ad():
    import render
    comp = render.render_ldap({"url": "ldaps://ad.banque.internal", "bind_dn": "x", "utilisateurs_dn": "ou=U",
                               "groupes_dn": "ou=G", "type": "ad"}, {"LDAP_BIND_PASSWORD": "p"})
    prov = comp["org.keycloak.storage.UserStorageProvider"][0]
    mapper = prov["subComponents"]["org.keycloak.storage.ldap.mappers.LDAPStorageMapper"][0]["config"]
    assert mapper["user.roles.retrieve.strategy"] == ["LOAD_GROUPS_BY_MEMBER_ATTRIBUTE_RECURSIVELY"]
    assert prov["config"]["pagination"] == ["true"]  # grands annuaires : lecture paginée par Keycloak aussi
    comp = render.render_ldap({"url": "ldap://ol", "bind_dn": "x", "utilisateurs_dn": "ou=U", "groupes_dn": "ou=G",
                               "type": "other"}, {"LDAP_BIND_PASSWORD": "p"})
    m = comp["org.keycloak.storage.UserStorageProvider"][0]["subComponents"]["org.keycloak.storage.ldap.mappers.LDAPStorageMapper"][0]
    assert m["config"]["user.roles.retrieve.strategy"] == ["LOAD_GROUPS_BY_MEMBER_ATTRIBUTE"]


# ── 3.23 · Limites RÉELLES de l'annuaire, lues dans l'annuaire lui-même ──────────────────────────────
@pytest.fixture(scope="module")
def ad_modifie(tmp_path_factory):
    """Banque qui a MODIFIÉ ses limites AD : 700 résultats par page, 1 000 valeurs par attribut."""
    import os
    d = tmp_path_factory.mktemp("ad2")
    (d / "ad.ldif").write_text(_ldif_grand())
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    p = subprocess.Popen([sys.executable, str(ROOT / "tests/annuaire/serveur_ldap.py"), str(port), str(d / "ad.ldif"), "ad"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                         env={**os.environ, "SOVRA_TEST_MAXPAGE": "300", "SOVRA_TEST_MAXVAL": "1000"})
    assert p.stdout.readline().strip() == "PRET"
    yield {"url": f"ldap://127.0.0.1:{port}", "bind_dn": "cn=svc,ou=U,dc=ad,dc=test",
           "utilisateurs_dn": "ou=U,dc=ad,dc=test", "groupes_dn": "ou=G,dc=ad,dc=test"}
    p.terminate()
    p.wait(timeout=10)


def test_diagnostic_limites_par_defaut(grand_ad):
    d = ga.diagnostic_ad(ga.connexion_ldap(grand_ad, "lecture"))
    assert d["active_directory"] and d["pagination"] and d["niveau_fonctionnel"] == "2016"
    assert d["limites"]["MaxPageSize"] == 1000 and d["limites"]["MaxValRange"] == 1500
    assert d["alertes"] == [] and d["page_conseillee"] == 500


def test_diagnostic_limites_modifiees_par_la_banque_et_lecture_adaptee(ad_modifie):
    c = ga.connexion_ldap(ad_modifie, "lecture")
    d = ga.diagnostic_ad(c)
    assert d["limites"]["MaxPageSize"] == 300 and d["page_conseillee"] == 300
    assert any("MaxPageSize modifié" in a for a in d["alertes"]) and any("MaxValRange modifié" in a for a in d["alertes"])
    corr = {"GG-SOVRA-CI": "ci", "GG-SOVRA-CM": "cm"}
    fil = {"ci": {"zone": "umoa"}, "cm": {"zone": "cemac"}}
    users = ga.lire_ldap(ga.connexion_ldap(ad_modifie, "lecture"), ad_modifie["utilisateurs_dn"], ad_modifie["groupes_dn"],
                         "uid", mode="ad", correspondance=corr, page=d["page_conseillee"])
    assert len(users) == 3701 and ga.analyser(users, corr, fil)["par_filiale"] == {"ci": 3200, "cm": 300}
    users = ga.lire_ldap(ga.connexion_ldap(ad_modifie, "lecture"), ad_modifie["utilisateurs_dn"], ad_modifie["groupes_dn"],
                         "uid", mode="generique", page=d["page_conseillee"])  # plages de 1 000 membres
    assert ga.analyser(users, corr, fil)["par_filiale"] == {"ci": 3200, "cm": 300}


class FauxKeycloak:
    """API d'administration de Keycloak (composants), alimentée par la configuration que SOVRA génère."""

    def __init__(self, comp):
        prov = dict(comp["org.keycloak.storage.UserStorageProvider"][0], id="p1")
        self.mappers = [dict(m, id=f"m{i}") for i, m in
                        enumerate(prov.pop("subComponents")["org.keycloak.storage.ldap.mappers.LDAPStorageMapper"])]
        self.prov, self.appels = prov, []

    def call(self, m, path, headers=None, **kw):
        self.appels.append((m, path))
        assert m == "GET"  # vérification en lecture seule
        if "parent=p1" in path:
            return self.mappers
        return [self.prov]


def test_verification_de_keycloak():
    import render
    ld = {"url": "ldaps://ad", "bind_dn": "x", "utilisateurs_dn": "ou=U", "groupes_dn": "ou=G", "type": "ad"}
    kc = FauxKeycloak(render.render_ldap(ld, {"LDAP_BIND_PASSWORD": "p"}))
    v = ga.verifier_keycloak(kc, "/admin/realms/sovra", {}, "ad")
    assert v["conforme"], v["constats"]
    kc.mappers[0]["config"]["user.roles.retrieve.strategy"] = ["LOAD_GROUPS_BY_MEMBER_ATTRIBUTE"]
    kc.prov["config"]["editMode"] = ["WRITABLE"]
    v = ga.verifier_keycloak(kc, "/admin/realms/sovra", {}, "ad")
    assert not v["conforme"] and any("groupes imbriqués d'AD ignorés" in c for c in v["constats"])
    assert any("pourrait écrire" in c for c in v["constats"])
