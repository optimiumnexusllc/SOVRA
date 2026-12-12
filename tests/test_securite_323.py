"""3.23 — lecture de la mémoire par root (contrôle et fermeture), coffre scellé par HSM, adresses de bascule."""
import copy
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import render  # noqa: E402
import securite_memoire as sm  # noqa: E402

HW = {"cpu_cores": 32, "avx2": True, "ram_gb": 128, "gpu_count": 0, "gpu_vendor": "none"}


def _systeme(tmp, **v):
    """Faux /proc et /sys d'un serveur."""
    defaut = {"proc/sys/kernel/yama/ptrace_scope": "1", "sys/kernel/security/lockdown": "[none] integrity confidentiality",
              "proc/swaps": "Filename Type Size Used Priority\n/dev/sda2 partition 8G 0 -2",
              "proc/sys/kernel/core_pattern": "|/usr/lib/systemd/systemd-coredump %P", "proc/sys/fs/suid_dumpable": "2",
              "proc/sys/kernel/kexec_load_disabled": "0", "proc/sys/kernel/kptr_restrict": "0",
              "proc/sys/kernel/unprivileged_bpf_disabled": "0", "proc/sys/kernel/perf_event_paranoid": "1",
              "proc/cpuinfo": "processor : 0\nflags : fpu sse avx2\n"}
    for k, val in {**defaut, **v}.items():
        p = tmp / k
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(val)
    return tmp


def test_serveur_par_defaut_memoire_ouverte(tmp_path):
    r = sm.controler(_systeme(tmp_path))
    e = {x["controle"]: x["etat"] for x in r}
    assert e["ptrace"] == "ko" and e["lockdown"] == "ko" and e["swap"] == "ko" and e["vm_confidentielle"] == "ko"
    assert sm.verdict(r).startswith("ouvert")


def test_appliquer_ferme_ce_qui_se_ferme_sans_redemarrer(tmp_path):
    racine = _systeme(tmp_path, **{"proc/swaps": "Filename Type Size Used Priority\n"})
    faits = sm.appliquer(racine)
    assert "kernel/yama/ptrace_scope" in faits and (racine / "proc/sys/kernel/yama/ptrace_scope").read_text() == "3"
    assert (racine / "proc/sys/kernel/kexec_load_disabled").read_text() == "1"
    conf = (racine / "etc/sysctl.d/90-sovra-memoire.conf").read_text()
    assert "kernel.yama.ptrace_scope = 3" in conf  # permanent
    e = {x["controle"]: x["etat"] for x in sm.controler(racine)}
    assert e["ptrace"] == "ok" and e["kexec_load_disabled"] == "ok" and e["lockdown"] == "ko"  # lockdown : au démarrage


def test_verdicts_progressifs(tmp_path):
    racine = _systeme(tmp_path, **{"proc/sys/kernel/yama/ptrace_scope": "3", "proc/swaps": "Filename\n",
                                   "sys/kernel/security/lockdown": "none integrity [confidentiality]"})
    assert sm.verdict(sm.controler(racine)).startswith("difficile")
    (racine / "dev").mkdir()
    (racine / "dev/sev-guest").write_text("")
    assert sm.verdict(sm.controler(racine)).startswith("fermé")


def test_swap_chiffre_accepte(tmp_path):
    racine = _systeme(tmp_path, **{"proc/swaps": "Filename\n/dev/dm-3 partition 8G 0 -2\n/dev/zram0 partition 2G 0 100"})
    assert {x["controle"]: x["etat"] for x in sm.controler(racine)}["swap"] == "ok"


def _cfg_hsm(**h):
    c = yaml.safe_load((ROOT / "sovra.yaml").read_text())
    c["aegis"] = copy.deepcopy(c["aegis"])
    c["aegis"]["coffre_hsm"] = {**c["aegis"]["coffre_hsm"], "actif": True, **h}
    return c


def test_coffre_hsm_rendu_sans_secret_dans_la_configuration():
    c = _cfg_hsm(image="registre.banque.local/openbao-hsm:2.5", lib="/hsm/libcs_pkcs11.so")
    p = render.Plan(c, HW)
    h, pin = render.valider_coffre_hsm(c, p, {"BAO_HSM_PIN": "1234-secret"})
    seal = render.coffre_hsm_seal(h)
    assert 'seal "pkcs11"' in seal and 'key_label      = "sovra-coffre"' in seal and "1234" not in seal
    ov = render.render_coffre_hsm_override(h)
    assert "openbao-hsm:2.5" in ov and "openbao-hsm.env" in ov and "1234" not in ov and ":ro" in ov
    assert any("AVANT l'initialisation" in w for w in p.warnings)


def test_coffre_hsm_refuse_sans_pin_ni_image():
    c = _cfg_hsm()
    p = render.Plan(c, HW)
    render.valider_coffre_hsm(c, p, {})
    err = " | ".join(p.errors)
    assert "coffre_hsm.image" in err and "code PIN absent" in err


def test_option_vecteurs_validee():
    c = yaml.safe_load((ROOT / "sovra.yaml").read_text())
    c["groupe"] = {**c["groupe"], "actif": True}
    c["groupe"]["filiales"] = {**c["groupe"]["filiales"], "cm": {**c["groupe"]["filiales"]["cm"], "vecteurs": "aucun"}}
    p = render.Plan(c, HW)
    assert not p.errors and p.groupe["filiales"]["cm"]["vecteurs"] == "aucun"
    c["groupe"]["filiales"]["cm"]["vecteurs"] = "partout"
    assert any("vecteurs : memoire ou aucun" in e for e in render.Plan(c, HW).errors)


def test_k8s_adresses_de_bascule_et_hsm():
    import k8s
    c = _cfg_hsm(image="registre.banque.local/openbao-hsm:2.5")
    env = k8s.load_env(ROOT / "versions.env")
    env.update({k: "x" for k in ("CORTEX_CHAT_MODEL", "CORTEX_EMBED_MODEL", "CORTEX_RERANK_MODEL", "POSTGRES_PASSWORD",
                                 "SOVRA_BRAND", "SOVRA_ORG")})
    env.update({"SOVRA_DOMAIN": "sovra.banque.local", "CLES_SOURCE": "transit", "CORTEX_GPU_MEM_UTIL": "0.9",
                "CORTEX_MAX_CONTEXT": "8192", "SOVRA_LAYERS": "bastion,cortex,codex,aegis,ledger,augur,mandate,prism,atrium"})
    docs = k8s.build(c, env)
    tout = [d for v in docs.values() for d in (v if isinstance(v, list) else [v])]
    core = next(d for d in tout if d.get("kind") == "Deployment" and d["metadata"]["name"] == "sovra-core")
    ev = {e["name"]: e.get("value") for e in core["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert len(ev["COFFRE_ADRESSES"].split(",")) == 3
    vault = next(d for d in tout if d.get("kind") == "StatefulSet" and d["metadata"]["name"] == "aegis-vault")
    ct = vault["spec"]["template"]["spec"]["containers"][0]
    assert ct["image"].endswith("openbao-hsm:2.5") and any(e["name"] == "BAO_HSM_PIN" for e in ct["env"])
    cm = next(d for d in tout if d.get("kind") == "ConfigMap" and "sovra.hcl" in (d.get("data") or {}))
    assert 'seal "pkcs11"' in cm["data"]["sovra.hcl"]
