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
f = os.environ["ETAT_IPT"]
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
    for nom, code in (("iptables", FAUX_IPT), ("docker", FAUX_DOCKER)):
        (fb / nom).write_text(code)
        (fb / nom).chmod(0o755)
    etat = tmp_path / "ipt.json"
    etat.write_text(json.dumps({"DOCKER-USER": ["-j RETURN"]}))
    monkeypatch.setenv("PATH", f"{fb}:{os.environ['PATH']}")
    monkeypatch.setenv("ETAT_IPT", str(etat))
    monkeypatch.setenv("ID_RESEAU", "aaaaaaaaaaaa1111")
    monkeypatch.setattr(sorties, "VERROU", tmp_path / "verrou")
    monkeypatch.setattr(sorties, "SUSPENSION", tmp_path / "suspendues")
    return lambda: json.loads(etat.read_text())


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


def test_ipv6_refuse_d_annoncer_une_protection(pare_feu, monkeypatch):
    monkeypatch.setenv("IPV6", "1")
    with pytest.raises(sorties.SortiesError, match="IPv6"):
        sorties.appliquer(sorties.INTERNES, [])


def test_suspension_respectee_par_la_minuterie(pare_feu, tmp_path):
    import time
    sorties.SUSPENSION.write_text(str(time.time() + 600))
    assert sorties.suspendu() and sorties.main(["", "appliquer", "--si-non-suspendu"]) == 0
    assert not any("SOVRA" in r for r in pare_feu()["DOCKER-USER"])   # pas reposées pendant la suspension


def test_metadonnees_cloud_jamais_autorisees_par_defaut():
    assert not any(c.startswith("169.254") for c in sorties.INTERNES)
