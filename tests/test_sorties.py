"""Sorties réseau des conteneurs sous Docker Compose (3.31) : règles iptables calculées et validation."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import sorties  # noqa: E402


def test_regles_dans_l_ordre_et_refus_final():
    r = sorties.regles("br-abc", ["10.0.0.0/8"], [{"cidr": "203.0.113.10", "ports": [443], "motif": "miroir"}])
    texte = [" ".join(x) for x in r]
    assert texte[0].startswith("-m conntrack --ctstate ESTABLISHED,RELATED")       # réponses : toujours
    assert texte[1] == "-o br-abc -j RETURN"                                          # entre conteneurs
    assert "-d 10.0.0.0/8 -j RETURN" in texte                                         # réseau de la banque
    assert "-d 203.0.113.10/32 -p tcp -m multiport --dports 443 -j RETURN" in texte   # destination déclarée
    assert texte[-2].endswith('--log-prefix SOVRA-SORTIE-REFUSEE ') and texte[-1].startswith("-j REJECT")


def test_par_defaut_restreint_avec_reseaux_prives():
    mode, internes, autorisees = sorties.reglages({})
    assert mode == "restreint" and "192.168.0.0/16" in internes and autorisees == []


@pytest.mark.parametrize("cfg, message", [
    ({"autorisees": [{"cidr": "0.0.0.0/0", "motif": "tout"}]}, "tout Internet"),
    ({"autorisees": [{"cidr": "203.0.113.0/24"}]}, "motif"),
    ({"autorisees": [{"cidr": "pas-un-reseau", "motif": "x"}]}, "CIDR"),
    ({"autorisees": [{"cidr": "203.0.113.1", "ports": [70000], "motif": "x"}]}, "port"),
    ({"mode": "permissif"}, "restreint ou ouvert"),
])
def test_declarations_invalides_refusees(cfg, message):
    with pytest.raises(sorties.SortiesError, match=message):
        sorties.reglages({"platform": {"sorties": cfg}})


# ── Comportement réel des poses, avec iptables et docker simulés (état des chaînes dans un fichier) ─────────────
import json  # noqa: E402
import os  # noqa: E402

FAUX_IPT = r'''#!/usr/bin/env python3
import json, os, sys
f = os.environ["ETAT_IPT"] + ("6" if "ip6" in os.path.basename(sys.argv[0]) else "")
e = json.load(open(f))
a = [x for x in sys.argv[1:] if x != "-w"]
op, ch = a[0], (a[1] if len(a) > 1 else None)
def fin(c=0): json.dump(e, open(f, "w")); sys.exit(c)
if op == "-S":
    if ch not in e: fin(1)
    print("-N " + ch); [print(f"-A {ch} {r}") for r in e[ch]]; fin()
if op == "-N": e[ch] = []; fin()
if op == "-F": e[ch] = []; fin()
if op == "-X": e.pop(ch); fin()
if op == "-A": e[ch].append(" ".join(a[2:])); fin()
if op == "-I": e[ch].insert(int(a[2]) - 1, " ".join(a[3:])); fin()
if op == "-D":
    r = " ".join(a[2:])
    if r not in e[ch]: fin(1)
    e[ch].remove(r); fin()
if op == "-L":
    [print(f"7 420 {r.split('-j ')[1].split()[0]} all -- * * 0.0.0.0/0 0.0.0.0/0") for r in e[ch]]; fin()
fin(2)
'''
FAUX_DOCKER = r'''#!/usr/bin/env python3
import json, os
print(json.dumps([{"Id": os.environ["ID_RESEAU"], "Options": {}, "EnableIPv6": os.environ.get("IPV6") == "1"}]))
'''


@pytest.fixture
def pare_feu(tmp_path, monkeypatch):
    fb = tmp_path / "bin"
    fb.mkdir()
    for nom, code in (("iptables", FAUX_IPT), ("ip6tables", FAUX_IPT), ("docker", FAUX_DOCKER)):
        (fb / nom).write_text(code)
        (fb / nom).chmod(0o755)
    etat = tmp_path / "ipt.json"
    etat.write_text(json.dumps({"DOCKER-USER": ["-j RETURN"]}))
    Path(str(etat) + "6").write_text(json.dumps({"DOCKER-USER": ["-j RETURN"]}))
    monkeypatch.setenv("PATH", f"{fb}:{os.environ['PATH']}")
    monkeypatch.setenv("ETAT_IPT", str(etat))
    monkeypatch.setenv("ID_RESEAU", "aaaaaaaaaaaa1111")
    monkeypatch.setattr(sorties, "VERROU", tmp_path / "verrou")
    monkeypatch.setattr(sorties, "SUSPENSION", tmp_path / "suspendues")
    return lambda famille=4: json.loads(Path(str(etat) + ("6" if famille == 6 else "")).read_text())


def test_pose_puis_bascule_sans_instant_ouvert(pare_feu):
    sorties.appliquer(sorties.INTERNES, [])
    e = pare_feu()
    assert e["DOCKER-USER"][0] == "-i br-aaaaaaaaaaaa -j SOVRA-SORTIES-A" and e["SOVRA-SORTIES-A"][-1].startswith("-j REJECT")
    assert sorties.etat()[0] is True
    sorties.appliquer(sorties.INTERNES, [{"cidr": "203.0.113.9", "motif": "miroir"}])   # repose : chaîne B, A retirée
    e = pare_feu()
    assert [r for r in e["DOCKER-USER"] if "SOVRA" in r] == ["-i br-aaaaaaaaaaaa -j SOVRA-SORTIES-B"]
    assert "SOVRA-SORTIES-A" not in e and any("203.0.113.9" in r for r in e["SOVRA-SORTIES-B"])


def test_reseau_recree_detecte_puis_repose(pare_feu, monkeypatch):
    sorties.appliquer(sorties.INTERNES, [])
    monkeypatch.setenv("ID_RESEAU", "bbbbbbbbbbbb2222")          # sovra down / up : nouveau pont
    actif, _, detail = sorties.etat()
    assert actif is False and "ancien pont" in detail             # plus jamais « EN PLACE » à tort
    sorties.appliquer(sorties.INTERNES, [])
    e = pare_feu()
    assert [r for r in e["DOCKER-USER"] if "SOVRA" in r] == ["-i br-bbbbbbbbbbbb -j SOVRA-SORTIES-B"]
    assert sorties.etat()[0] is True


def test_chaine_sans_refus_final_signalee(pare_feu):
    sorties.appliquer(sorties.INTERNES, [])
    e = pare_feu()
    e["SOVRA-SORTIES-A"].pop()                                    # refus final perdu (pose interrompue, rechargement)
    open(os.environ["ETAT_IPT"], "w").write(json.dumps(e))
    assert sorties.etat()[0] is False


def test_ipv6_filtre_comme_ipv4(pare_feu, monkeypatch):
    monkeypatch.setenv("IPV6", "1")
    internes = sorties.INTERNES + ["fd00:77::/48"]               # préfixe IPv6 interne déclaré par la banque
    assert "IPv4 et IPv6" in sorties.appliquer(internes, [{"cidr": "2001:db8::10", "ports": [443], "motif": "m"}])
    e4, e6 = pare_feu(4), pare_feu(6)
    assert e6["DOCKER-USER"][0] == "-i br-aaaaaaaaaaaa -j SOVRA-SORTIES-A"
    c6 = e6["SOVRA-SORTIES-A"]
    assert c6[-1] == "-j REJECT --reject-with icmp6-port-unreachable" and "-d fd00:77::/48 -j RETURN" in c6
    assert any("2001:db8::10/128" in x for x in c6) and not any("2001:db8" in x for x in e4["SOVRA-SORTIES-A"])
    assert not any("10.0.0.0/8" in x for x in c6) and not any("fd00:77" in x for x in e4["SOVRA-SORTIES-A"])
    assert sorties.etat()[0] is True


def test_ipv6_sans_regles_jamais_annonce_en_place(pare_feu, monkeypatch):
    sorties.appliquer(sorties.INTERNES, [])             # posé quand le réseau était IPv4 seul
    monkeypatch.setenv("IPV6", "1")                     # réseau recréé avec IPv6
    actif, _, detail = sorties.etat()
    assert actif is False and "ip6tables" in detail


def test_ipv6_sans_ip6tables_ipv4_filtre_mais_echec_franc(pare_feu, monkeypatch):
    monkeypatch.setenv("IPV6", "1")
    open(os.environ["ETAT_IPT"] + "6", "w").write(json.dumps({}))      # pas de DOCKER-USER IPv6
    with pytest.raises(sorties.SortiesError, match="IPv6 NON filtrées"):
        sorties.appliquer(sorties.INTERNES, [])
    assert any("SOVRA" in r for r in pare_feu(4)["DOCKER-USER"])       # l'IPv4 n'est pas laissé ouvert pour autant
    actif, _, detail = sorties.etat()
    assert actif is False and "ip6tables" in detail                     # mais jamais annoncé « en place »


def test_ip6tables_absent_message_clair(pare_feu, monkeypatch, tmp_path):
    monkeypatch.setenv("IPV6", "1")
    sorties.appliquer(sorties.INTERNES, [])                              # posé dans les deux familles
    (Path(os.environ["PATH"].split(":")[0]) / "ip6tables").unlink()       # puis ip6tables retiré du serveur
    actif, _, detail = sorties.etat()                                    # pas de trace d'erreur
    assert actif is False and "ip6tables" in detail


def test_chaine_coupee_apres_le_refus_des_metadonnees_signalee(pare_feu):
    sorties.appliquer(sorties.INTERNES, [])
    e = pare_feu()
    c = e["SOVRA-SORTIES-A"]
    e["SOVRA-SORTIES-A"] = c[:next(i for i, r in enumerate(c) if "169.254" in r) + 1]   # coupée : refus ciblé en dernier
    open(os.environ["ETAT_IPT"], "w").write(json.dumps(e))
    assert sorties.etat()[0] is False


def test_metadonnees_refusees_avant_les_reseaux_internes():
    for f, meta, interne in ((4, "169.254.169.254/32", "10.0.0.0/8"), (4, "100.100.100.200/32", "100.64.0.0/10"),
                             (6, "fd00:ec2::254/128", "fc00::/7")):
        t = [" ".join(x) for x in sorties.regles("br-x", sorties.INTERNES + ["fc00::/7"], [], f)]
        assert t.index(next(x for x in t if meta in x)) < t.index(f"-d {interne} -j RETURN")
        assert "REJECT" in next(x for x in t if meta in x)


def test_suspension_respectee_par_la_minuterie(pare_feu, tmp_path):
    import time
    sorties.SUSPENSION.write_text(str(time.time() + 600))
    assert sorties.suspendu() and sorties.main(["", "appliquer", "--si-non-suspendu"]) == 0
    assert not any("SOVRA" in r for r in pare_feu()["DOCKER-USER"])   # pas reposées pendant la suspension


def test_metadonnees_cloud_jamais_autorisees_par_defaut():
    assert not any(c.startswith("169.254") for c in sorties.INTERNES)


def test_resolveurs_publics_signales(tmp_path):
    f = tmp_path / "resolv.conf"
    f.write_text("# x\nnameserver 127.0.0.53\nnameserver 10.0.0.2\nnameserver 168.63.129.16\nnameserver fe80::1%eth0\n"
                 "nameserver 2001:4860:4860::8888\noptions edns0\n")
    assert sorties.resolveurs_publics((str(tmp_path / "absent"), str(f))) == ["168.63.129.16", "2001:4860:4860::8888"]


def test_dns_internes_valide():
    assert sorties.dns_internes({"platform": {"sorties": {"dns": ["10.0.0.53", "fd00:53::1"]}}}) == ["10.0.0.53", "fd00:53::1"]
    assert sorties.dns_internes({}) == []
    for mauvais in (["127.0.0.53"], ["pas-une-ip"], "10.0.0.53", ["fe80::1"]):
        with pytest.raises(sorties.SortiesError, match="platform.sorties.dns"):
            sorties.dns_internes({"platform": {"sorties": {"dns": mauvais}}})
