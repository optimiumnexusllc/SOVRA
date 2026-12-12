"""Laboratoire réseau sur le NOYAU Linux : un espace réseau par pays, un routeur « WAN » entre eux.

Ce n'est plus un relais applicatif : les paquets traversent de vraies piles TCP/IP distinctes, des liens veth
avec leur propre MTU, un routage IP, un débit limité (tbf) et un pare-feu (iptables : pertes aléatoires,
coupure franche, ICMP filtré, MSS clamping). Requiert root et pyroute2 ; sinon les tests sont ignorés.

    centrale (10.31.1.2) ── c0 | w1 ── [ wan : routeur ] ── w2 | g0 ── nationale (10.31.2.2)
    hôte des tests (10.31.9.1) ── h0 | c9 (10.31.9.2) : accès à l'API de l'instance centrale
"""
import os
import subprocess

ESPACES = ("sv_c", "sv_wan", "sv_gh")


def disponible():
    if os.geteuid() != 0:
        return "root requis (espaces réseau du noyau)"
    try:
        import pyroute2  # noqa: F401
    except ImportError:
        return "pyroute2 absent"
    for outil in ("nsenter", "iptables"):
        if subprocess.run(["which", outil], capture_output=True).returncode:
            return f"{outil} absent"
    return None


def ns(nom, *cmd, check=True):
    return subprocess.run(["nsenter", f"--net=/var/run/netns/{nom}", *cmd], capture_output=True, text=True, check=check)


def iptables(nom, *regle):
    ns(nom, "iptables", "-w", *regle)


class Labo:
    def __init__(self):
        from pyroute2 import IPRoute, NetNS, netns
        self.netns, self.NetNS = netns, NetNS
        self.detruire()
        for n in ESPACES:
            netns.create(n)
        ip = IPRoute()
        for a, b, na, nb in (("c0", "w1", "sv_c", "sv_wan"), ("w2", "g0", "sv_wan", "sv_gh"), ("h0", "c9", None, "sv_c")):
            ip.link("add", ifname=a, kind="veth", peer=b)
            for ifn, n in ((a, na), (b, nb)):
                if n:
                    ip.link("set", index=ip.link_lookup(ifname=ifn)[0], net_ns_fd=n)
        i = ip.link_lookup(ifname="h0")[0]
        ip.addr("add", index=i, address="10.31.9.1", prefixlen=24)
        ip.link("set", index=i, state="up")
        ip.close()
        self._conf("sv_c", [("c0", "10.31.1.2"), ("c9", "10.31.9.2")], "10.31.1.1")
        self._conf("sv_wan", [("w1", "10.31.1.1"), ("w2", "10.31.2.1")], None)
        self._conf("sv_gh", [("g0", "10.31.2.2")], "10.31.2.1")
        ns("sv_wan", "sh", "-c", "echo 1 > /proc/sys/net/ipv4/ip_forward")

    def _conf(self, n, adresses, passerelle):
        h = self.NetNS(n)
        h.link("set", index=h.link_lookup(ifname="lo")[0], state="up")
        for ifn, a in adresses:
            i = h.link_lookup(ifname=ifn)[0]
            h.addr("add", index=i, address=a, prefixlen=24)
            h.link("set", index=i, state="up")
        if passerelle:
            h.route("add", dst="10.31.0.0/16", gateway=passerelle)
        h.close()

    def mtu(self, n, ifn, valeur):
        h = self.NetNS(n)
        h.link("set", index=h.link_lookup(ifname=ifn)[0], mtu=valeur)
        h.close()

    def debit(self, n, ifn, kbit):
        """Débit limité (tbf, file d'attente du noyau) — lien inter-pays typique."""
        h = self.NetNS(n)
        i = h.link_lookup(ifname=ifn)[0]
        try:
            h.tc("del", "tbf", i, handle="1:")
        except Exception:
            pass
        if kbit:
            h.tc("add", "tbf", i, handle="1:", rate=f"{kbit}kbit", burst=16000, latency="400ms")
        h.close()

    def reinitialiser_parefeu(self):
        for n in ESPACES:
            for t in ("filter", "mangle"):
                ns(n, "iptables", "-w", "-t", t, "-F", check=False)

    def detruire(self):
        from pyroute2 import netns
        for n in ESPACES:
            if n in netns.listnetns():
                netns.remove(n)
        subprocess.run(["sh", "-c", "ip link del h0 2>/dev/null; true"])
        try:
            from pyroute2 import IPRoute
            ip = IPRoute()
            for i in ip.link_lookup(ifname="h0"):
                ip.link("del", index=i)
            ip.close()
        except Exception:
            pass
