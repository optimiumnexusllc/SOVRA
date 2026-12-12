#!/usr/bin/env python3
"""SOVRA — « sovra securite memoire » : qui peut lire la mémoire de SOVRA Core et d'OpenBao sur ce serveur ?

Le mode transit retire les clés de SOVRA Core, mais les données en cours de traitement (et les clés dans OpenBao)
restent en mémoire. Un administrateur root du serveur dispose par défaut de plusieurs voies pour la lire :
ptrace (gdb, /proc/<pid>/mem, process_vm_readv), /dev/mem et /proc/kcore, les vidages mémoire, le swap,
le redémarrage à chaud sur un autre noyau (kexec), les modules et sondes du noyau (BPF, kprobes).

Ce contrôle mesure lesquelles sont fermées, et « --appliquer » ferme celles qui se ferment sans redémarrer
(sysctl). Certaines fermetures sont IRRÉVERSIBLES jusqu'au prochain redémarrage — c'est voulu : un root qui
redémarre pour les rouvrir vide la mémoire, et le coffre se rescelle (les dépositaires ou le HSM doivent alors
intervenir, ce qui se voit).

Seule une machine virtuelle confidentielle (AMD SEV-SNP, Intel TDX) protège la mémoire contre l'hyperviseur et
contre le root du système hôte ; ce contrôle la détecte mais ne peut pas la créer.
"""
import json
import os
import sys
from pathlib import Path

SYSCTL = {  # paramètre → (valeur cible, pourquoi)
    "kernel/yama/ptrace_scope": ("3", "ptrace interdit à tous, root compris (gdb, /proc/<pid>/mem, process_vm_readv) ; "
                                      "irréversible jusqu'au redémarrage"),
    "kernel/kexec_load_disabled": ("1", "pas de redémarrage à chaud sur un noyau qui viderait la mémoire ; irréversible"),
    "kernel/kptr_restrict": ("2", "adresses du noyau masquées"),
    "kernel/unprivileged_bpf_disabled": ("1", "BPF réservé aux administrateurs"),
    "kernel/perf_event_paranoid": ("2", "pas d'observation des processus par perf"),
    "fs/suid_dumpable": ("0", "pas de vidage mémoire des processus privilégiés"),
}
FICHIER_SYSCTL = "/etc/sysctl.d/90-sovra-memoire.conf"


def _lire(racine, chemin):
    try:
        return (Path(racine) / chemin.lstrip("/")).read_text().strip()
    except OSError:
        return None


def controler(racine="/"):
    out = []

    def c(nom, etat, detail, correctif=""):
        out.append({"controle": nom, "etat": etat, "detail": detail, "correctif": correctif})

    # 1. ptrace : la voie la plus simple pour lire la mémoire d'un processus
    v = _lire(racine, "/proc/sys/kernel/yama/ptrace_scope")
    if v is None:
        c("ptrace", "ko", "module Yama absent : root (et le même utilisateur) peuvent lire la mémoire par ptrace",
          "noyau avec CONFIG_SECURITY_YAMA")
    elif v == "3":
        c("ptrace", "ok", "ptrace_scope=3 : aucun processus, root compris, ne peut s'attacher à SOVRA ni à OpenBao")
    else:
        c("ptrace", "ko" if v in ("0", "1") else "partiel",
          f"ptrace_scope={v} : root garde CAP_SYS_PTRACE et peut lire la mémoire", "sovra securite memoire --appliquer")
    # 2. accès direct à la mémoire physique et du noyau
    v = _lire(racine, "/sys/kernel/security/lockdown")
    mode = v[v.index("[") + 1:v.index("]")] if v and "[" in v else None
    if mode == "confidentiality":
        c("lockdown", "ok", "noyau verrouillé en confidentialité : /dev/mem, /proc/kcore, kprobes et BPF de lecture fermés")
    elif mode == "integrity":
        c("lockdown", "partiel", "verrouillage « integrity » : /proc/kcore et certaines sondes restent lisibles par root",
          "paramètre de démarrage lockdown=confidentiality")
    else:
        c("lockdown", "ko", "noyau non verrouillé : root peut lire la mémoire physique (/dev/mem, /proc/kcore)",
          "paramètre de démarrage lockdown=confidentiality (Secure Boot recommandé)")
    # 3. swap : la mémoire écrite sur disque survit à l'arrêt
    swaps = [ligne.split()[0] for ligne in (_lire(racine, "/proc/swaps") or "").splitlines()[1:] if ligne.strip()]
    clairs = [s for s in swaps if not ("zram" in s or "/dm-" in s or "/mapper/" in s)]
    if not swaps:
        c("swap", "ok", "aucun swap : la mémoire n'est jamais écrite sur disque")
    elif clairs:
        c("swap", "ko", f"swap en clair ({', '.join(clairs)}) : des pages de SOVRA ou d'OpenBao peuvent finir sur disque",
          "swapoff, ou swap chiffré (dm-crypt à clé éphémère) ou zram")
    else:
        c("swap", "ok", "swap chiffré ou en mémoire compressée uniquement")
    # 4. vidages mémoire
    cp = _lire(racine, "/proc/sys/kernel/core_pattern") or ""
    sd = _lire(racine, "/proc/sys/fs/suid_dumpable")
    if cp.startswith("|"):
        c("vidages", "partiel", f"vidages envoyés à {cp.split()[0][1:]} ; SOVRA Core s'en exclut lui-même "
                                "(non vidable), OpenBao non", "désactiver le collecteur ou --appliquer (suid_dumpable=0)")
    else:
        c("vidages", "ok" if sd in ("0", None) else "partiel",
          "SOVRA Core se déclare non vidable ; vidages écrits localement" + ("" if sd in ("0", None) else f", suid_dumpable={sd}"))
    # 5. autres sysctl
    for k, (cible, pourquoi) in SYSCTL.items():
        if k == "kernel/yama/ptrace_scope":
            continue
        v = _lire(racine, "/proc/sys/" + k)
        if v is None:
            continue
        ok = v == cible or (k in ("kernel/kptr_restrict", "kernel/perf_event_paranoid", "kernel/unprivileged_bpf_disabled")
                            and v.lstrip("-").isdigit() and int(v) >= int(cible))
        c(k.split("/")[-1], "ok" if ok else "partiel", f"{v} (cible {cible}) — {pourquoi}",
          "" if ok else "sovra securite memoire --appliquer")
    # 6. machine virtuelle confidentielle / chiffrement de la mémoire
    flags = ""
    for ligne in (_lire(racine, "/proc/cpuinfo") or "").splitlines():
        if ligne.startswith("flags"):
            flags = " " + ligne.split(":", 1)[1] + " "
            break
    if Path(racine, "dev/sev-guest").exists() or " sev_snp " in flags:
        c("vm_confidentielle", "ok", "VM confidentielle AMD SEV-SNP : mémoire chiffrée, illisible par l'hyperviseur et l'hôte")
    elif Path(racine, "dev/tdx_guest").exists() or " tdx_guest " in flags:
        c("vm_confidentielle", "ok", "VM confidentielle Intel TDX : mémoire chiffrée, illisible par l'hyperviseur et l'hôte")
    else:
        c("vm_confidentielle", "ko", "pas de VM confidentielle détectée : l'hyperviseur et l'hôte peuvent lire la mémoire",
          "déployer SOVRA Core et OpenBao dans des VM SEV-SNP ou TDX (choix d'infrastructure)")
    return out


def verdict(res):
    e = {r["controle"]: r["etat"] for r in res}
    if e.get("vm_confidentielle") == "ok" and e.get("ptrace") == "ok" and e.get("lockdown") == "ok":
        return "fermé : ni root du système invité, ni hôte ne lisent la mémoire par les voies connues"
    if e.get("ptrace") == "ok" and e.get("lockdown") == "ok" and e.get("swap") == "ok":
        return ("difficile : root ne lit plus la mémoire sans redémarrer (ce qui la vide et rescelle le coffre) ; "
                "l'hyperviseur ou l'hôte le peuvent encore")
    return "ouvert : root peut lire la mémoire de SOVRA Core et d'OpenBao"


def appliquer(racine="/", ecrire=True):
    """Ferme les voies qui se ferment sans redémarrer, et rend le réglage permanent (sysctl.d)."""
    faits = []
    lignes = ["# SOVRA — durcissement de l'accès à la mémoire (sovra securite memoire --appliquer)"]
    for k, (cible, pourquoi) in SYSCTL.items():
        lignes.append(f"# {pourquoi}\n{k.replace('/', '.')} = {cible}")
        p = Path(racine) / "proc/sys" / k
        if p.exists() and ecrire:
            try:
                v = p.read_text().strip()
                if v != cible and not (v.lstrip("-").isdigit() and int(v) > int(cible) and "ptrace" not in k):
                    p.write_text(cible)
                    faits.append(k)
            except OSError as e:
                faits.append(f"{k} : échec ({e.strerror})")
    if ecrire:
        f = Path(racine) / FICHIER_SYSCTL.lstrip("/")
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("\n".join(lignes) + "\n")
    return faits


def main(argv):
    racine = argv[argv.index("--racine") + 1] if "--racine" in argv else "/"
    if "--appliquer" in argv:
        faits = appliquer(racine)
        print(f"  ✔ {len(faits)} réglage(s) appliqué(s) ; permanents via {FICHIER_SYSCTL}")
        for f in faits:
            print(f"    · {f}")
        print("  Au prochain démarrage : ajouter lockdown=confidentiality à la ligne de commande du noyau.")
    res = controler(racine)
    if "--json" in argv:
        print(json.dumps({"controles": res, "verdict": verdict(res)}, ensure_ascii=False, indent=2))
        return 0
    sym = {"ok": "✔", "partiel": "◐", "ko": "✘"}
    for r in res:
        print(f"  {sym[r['etat']]} {r['controle']:<26} {r['detail']}")
        if r["correctif"] and r["etat"] != "ok":
            print(f"    → {r['correctif']}")
    print(f"\n  Lecture de la mémoire par root : {verdict(res)}")
    return 0 if all(r["etat"] == "ok" for r in res) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv) if os.name == "posix" else 0)
