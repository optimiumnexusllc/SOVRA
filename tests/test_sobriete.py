"""Plan de sobriété : le modèle choisi tient dans la mémoire qui reste vraiment (CPU, matériel modeste)."""
import json
import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import sobriete as sb  # noqa: E402
import sobriete_recette as sr  # noqa: E402

CATALOGUE = yaml.safe_load((ROOT / "sovra.yaml").read_text())["cortex"]["catalog"]["cpu"]
SOCLE = ["bastion", "cortex", "codex", "aegis"]


def emp(layers, prof=("cortex-ollama-cpu", "cortex-embed-cpu"), mesures=None):
    svc = sb.services_actifs(layers, list(prof))
    return sb.empreinte(svc, mesures), svc


def test_memoire_modele_suit_contexte_parallelisme_et_cache():
    f16 = sb.memoire_modele("qwen3:8b", 32768, 4, "f16")
    q8 = sb.memoire_modele("qwen3:8b", 32768, 4, "q8_0")
    assert f16 > 24  # l'ancien réglage (32 k × 4 en f16) dépassait à lui seul un serveur de 32 Go chargé
    assert q8 < f16 * 0.7  # le cache diminue de moitié, pas les poids
    assert sb.memoire_modele("qwen3:8b", 8192, 1, "q8_0") < 6.5
    assert sb.memoire_modele("inconnu", 4096, 1) is None


def test_moteur_compte_avec_le_modele_et_conteneurs_ponctuels_exclus():
    e, svc = emp(SOCLE)
    assert "cortex-ollama-cpu" in svc and "cortex-ollama-cpu" not in e
    assert "cortex-ollama-pull" not in svc and "bastion-s3-init" not in svc
    assert "cortex-rerank-cpu" not in svc  # profil distinct : coupable


def test_serveur_modeste_socle_sobre_16_go():
    e, svc = emp(SOCLE)
    p = sb.planifier(16, e, CATALOGUE, couches=svc)
    assert p["tient"] and p["modele"] == "qwen3:4b" and p["memoire_modele_go"] <= p["budget_modele_go"]
    assert p["contexte"] >= 4096 and p["cache_kv"] == "q8_0"


def test_plateforme_complete_sur_32_go_refusee_avec_conseils():
    layers = ["bastion", "ledger", "augur", "cortex", "codex", "mandate", "aegis", "prism", "atrium"]
    e, svc = emp(layers, ("cortex-ollama-cpu", "cortex-embed-cpu", "cortex-rerank-cpu", "codex-docling-cpu"))
    p = sb.planifier(32, e, CATALOGUE, couches=svc)
    assert not p["tient"] and p["suggestions"]
    assert p["suggestions"][0]["libere_go"] >= p["suggestions"][-1]["libere_go"]
    assert p["ram_minimale_go"] > 32


def test_mesures_remplacent_estimations():
    e, svc = emp(SOCLE, mesures={"aegis-presidio-analyzer": 0.4, "codex-qdrant": 0.2})
    assert e["aegis-presidio-analyzer"] == {"go": 0.4, "source": "mesure"}
    p = sb.planifier(16, e, CATALOGUE, couches=svc)
    assert p["sources_empreinte"] == "mixte"


def test_priorite_rapidite_plafonne_le_palier():
    e, svc = emp(SOCLE)
    rapide = sb.planifier(32, e, CATALOGUE, couches=svc)
    qualite = sb.planifier(32, e, CATALOGUE, couches=svc, priorite="qualite")
    assert rapide["modele"] == "qwen3:8b" and qualite["modele"] == "qwen3:14b"


def test_modele_rapide_seulement_si_marge():
    e, svc = emp(SOCLE)
    assert sb.planifier(16, e, CATALOGUE, couches=svc)["modele_rapide"] is None
    assert sb.planifier(32, e, CATALOGUE, couches=svc)["modele_rapide"] == "qwen3:1.7b"
    assert sb.planifier(32, e, CATALOGUE, couches=svc, rapide=False)["modele_rapide"] is None


def test_sans_avx2_plus_petit_modele_et_modele_impose():
    e, svc = emp(SOCLE)
    p = sb.planifier(128, e, CATALOGUE, avx2=False, couches=svc)
    assert p["modele"] == "qwen3:4b" and any("AVX2" in a for a in p["avertissements"])
    p = sb.planifier(16, e, CATALOGUE, force_modele="qwen3:14b", couches=svc)
    assert not p["tient"] and any("imposé" in a for a in p["avertissements"])


def test_parse_docker_stats_rapl_et_pointe(tmp_path):
    out = "sovra-bastion-postgres-1 1.5GiB / 31GiB\nsovra-codex-qdrant-1 512MiB / 31GiB\nautre-1 1GiB / 2GiB\n"
    assert sr.parse_stats(out) == {"bastion-postgres": 1.61, "codex-qdrant": 0.54}
    releves = iter([out, out.replace("1.5GiB", "2.5GiB"), out, "sovra-cortex-ollama-cpu-1 9GiB / 31GiB\n"])
    rep, p = sr.mesurer(run=lambda: next(releves), home=tmp_path, duree=0.03, pas=0.01, oom=lambda: "",
                        attendre=lambda s: time.sleep(s))
    assert rep["services"]["bastion-postgres"] == 2.68 and rep["methode"] == "pointe"  # la pointe, pas le dernier
    assert "cortex-ollama-cpu" not in rep["services"]  # le moteur est calibré par la recette
    assert json.loads(p.read_text())["services"]["codex-qdrant"] == 0.54
    z = tmp_path / "pc" / "intel-rapl:0"
    z.mkdir(parents=True)
    (z / "energy_uj").write_text("1000000")
    (z / "max_energy_range_uj").write_text("10000000")
    d = tmp_path / "pc" / "intel-rapl:0:2"
    d.mkdir()
    (d / "energy_uj").write_text("500")
    (d / "name").write_text("dram\n")
    r = sr.Rapl(tmp_path / "pc")
    assert r.perimetre == "processeur et mémoire"
    a = r.lire()
    (z / "energy_uj").write_text("500000")  # compteur repassé à zéro
    assert r.ecart_j(a, r.lire()) == 9.5
    assert sr.Rapl(tmp_path / "absent").lire() is None


def test_oom_et_swap(tmp_path):
    assert sr.oom_tues(lambda: "/sovra-bastion-postgres-1 false 0\n/sovra-codex-qdrant-1 true 2\n") == ["sovra-codex-qdrant-1"]
    m = tmp_path / "meminfo"
    m.write_text("SwapTotal:  4194304 kB\nSwapFree:   3145728 kB\n")
    assert sr.swap_utilise_go(m) == 1.0


def test_sources_d_energie_serveur():
    rep = {"/redfish/v1/Chassis": {"Members": [{"@odata.id": "/redfish/v1/Chassis/1"}]},
           "/redfish/v1/Chassis/1/Power": {"PowerControl": [{"PowerConsumedWatts": 250}]}}

    def ouvrir(ch):
        if ch not in rep:
            raise OSError(404)
        return rep[ch]
    s = sr.SourceRedfish("https://10.0.0.5", "u", "p", ouvrir=ouvrir)
    assert s.watts() == 250.0 and s.chemin.endswith("/Power")  # schéma Power (ancien) en repli
    rep["/redfish/v1/Chassis/1/EnvironmentMetrics"] = {"PowerWatts": {"Reading": 310}}
    s = sr.SourceRedfish("https://10.0.0.5", "u", "p", ouvrir=ouvrir)
    assert s.watts() == 310.0  # EnvironmentMetrics d'abord (schéma récent)
    assert sr.SourceIpmi(lambda: "Instantaneous power reading:   129 Watts\n").watts() == 129.0
    try:
        sr.SourceIpmi(lambda: "Instantaneous power reading: 0 Watts").watts()
        raise AssertionError("0 W doit être refusé")
    except RuntimeError:
        pass


def test_redfish_souverainete_et_secrets():
    import pytest
    with pytest.raises(SystemExit, match="souveraineté"):
        sr.source_serveur({"redfish": {"url": "https://bmc.example.com", "utilisateur": "${env:U}"}}, {})
    with pytest.raises(SystemExit, match="en clair"):
        sr.source_serveur({"redfish": {"url": "https://10.1.2.3", "utilisateur": "root", "mot_de_passe": "x"}}, {})


def test_wattmetre_integre_les_trapezes():
    pts = [(0.0, 100.0), (1.0, 200.0), (3.0, 200.0)]
    assert sr.Wattmetre.integrer(pts) == 150 + 400
    assert sr.Wattmetre.integrer(pts[:1]) is None


class _Fixe:
    perimetre = "serveur entier (test)"

    def __init__(self, w):
        self.w = w

    def watts(self):
        return self.w


def _paliers(monkeypatch, lat):
    def palier(api, n):
        time.sleep(0.05)
        return {"concurrence": n, "reussies": n, "echecs": 0, "duree_s": 0.05, "latence_mediane_s": lat[n],
                "latence_max_s": lat[n], "jetons_s": 10.0, "reponses_heure": int(n / lat[n] * 3600)}
    monkeypatch.setattr(sr, "palier", palier)


def test_recette_capacite_energie_et_calibration(tmp_path, monkeypatch):
    _paliers(monkeypatch, {1: 3.0, 2: 5.0, 4: 30.0})
    (tmp_path / "VERSION").write_text("x")
    plan = {"modele": "qwen3:4b", "contexte": 8192, "parallele": 1, "cache_kv": "q8_0", "memoire_modele_go": 3.74}
    rep, _ = sr.recette(None, latence_cible=20, questions_heure=6, rapl=sr.Rapl(tmp_path / "rien"), serveur=_Fixe(300.0),
                        repos_s=0.05, plan=plan, stats=lambda: "sovra-cortex-ollama-cpu-1 4.5GiB / 16GiB\n", oom=lambda: "",
                        meminfo=tmp_path / "absent", log=lambda *_: None, home=tmp_path, attendre=time.sleep,
                        pas_puissance=0.01, prix_kwh=100)
    assert rep["capacite"]["concurrence_tenue"] == 2 and rep["capacite"]["agents_servis"] == 1440 // 6
    p1 = rep["paliers"][0]
    assert rep["energie"]["source"] == "serveur entier (test)" and rep["energie"]["repos_w"] == 300.0
    assert p1["energie_serveur_j"] > 0 and p1["wh_par_reponse"] > 0 and "fcfa_par_reponse" in p1
    assert p1["energie_au_dessus_repos_j"] <= p1["energie_serveur_j"]  # le repos est retranché
    m = rep["memoire"]
    assert m["moteur_mesure_go"] == 4.83 and m["verdict"] == "dépassé"  # 4,83 > 3,74 × 1,10
    cal = json.loads((tmp_path / "data" / "empreinte-mesuree.json").read_text())["moteur"]
    assert cal["modele"] == "qwen3:4b" and cal["go"] == 4.83
    # sans source : rien d'inventé
    rep, _ = sr.recette(None, latence_cible=20, rapl=sr.Rapl(tmp_path / "rien"), stats=False, oom=False,
                        log=lambda *_: None, home=tmp_path)
    assert "agents_servis" not in rep["capacite"] and "non mesurée" in rep["energie"]["source"]
    assert "wh_par_reponse" not in rep["paliers"][0]


def test_calibration_corrige_le_plan():
    e, svc = emp(SOCLE)
    sans = sb.planifier(32, e, CATALOGUE, couches=svc)
    cal = {"modele": sans["modele"], "contexte": sans["contexte"], "parallele": sans["parallele"],
           "cache_kv": "q8_0", "go": sans["memoire_modele_go"] * 1.5}
    avec = sb.planifier(32, e, CATALOGUE, couches=svc, calibration=cal)
    assert avec["memoire_modele_source"] == "mesure" and sans["memoire_modele_source"] == "estimation"
    assert avec["memoire_modele_go"] > sans["memoire_modele_go"] or avec["contexte"] < sans["contexte"] \
        or avec["parallele"] < sans["parallele"]
    # même modèle, autres réglages : l'écart mesuré s'applique, jamais à la baisse
    v, c = sb.memoire_calibree(cal["modele"], 4096, 1, "q8_0", cal)
    assert c and v >= sb.memoire_modele(cal["modele"], 4096, 1, "q8_0")
    v, _ = sb.memoire_calibree(cal["modele"], 4096, 1, "q8_0", {**cal, "go": 0.1})
    assert v == sb.memoire_modele(cal["modele"], 4096, 1, "q8_0")


def test_simulation_d_achat():
    hw = {"cpu_cores": 16, "avx2": True}
    cfg = yaml.safe_load((ROOT / "sovra.yaml").read_text())
    rows = sr.simuler([8, 16, 32], cfg, hw, sobre=True)
    assert [r["tient"] for r in rows] == [False, True, True] and rows[2]["modele"] == "qwen3:8b"


def test_candidats_admis_seulement_s_ils_tiennent():
    sys.path.insert(0, str(ROOT / "lib"))
    import render
    cfg = yaml.safe_load((ROOT / "sovra.yaml").read_text())
    cfg["sobriete"].update(profil="sobre", candidats=["qwen3:1.7b", "qwen3:30b-a3b"])
    p = render.Plan(cfg, {"cpu_cores": 16, "avx2": True, "ram_gb": 32, "gpu_count": 0, "gpu_vendor": "none"})
    assert [c["nom"] for c in p.candidats] == ["qwen3:1.7b"] and p.candidats[0]["alias"] == "sovra-candidat-1"
    assert any("qwen3:30b-a3b écarté" in w for w in p.warnings)
