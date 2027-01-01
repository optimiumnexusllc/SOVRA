"""3.71 : délais de notification des cyberincidents majeurs (UMOA, circulaire n° 011-2026/CB/CS)."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.chaines import CYBERINCIDENT, REGLES_CYBER, donnees_cyberincident
from app.cyberincidents import REGLES, Cyberincidents, analyser, generer_demo, lire_incidents, valider_parametres

T0 = datetime(2027, 1, 10, 8, 0, tzinfo=timezone.utc)
P = valider_parametres({})


def iso(d):
    return d.isoformat()


def regles(r):
    return sorted(a["regle"] for a in r["anomalies"])


def inc(ref="I1", h=0, q="majeur", **kw):
    return {"reference": ref, "detection": iso(T0 - timedelta(hours=h)), "qualification": q, **kw}


def test_definitions_et_parametres():
    assert set(REGLES) <= set(REGLES_CYBER) and CYBERINCIDENT["prefixe"] == "CYB"
    assert P["delais"] == {"notification": 10, "point_36h": 36, "rapport_detaille": 72, "post_incident": 720}
    p = valider_parametres({"delais": {"notification": 4}})
    assert p["delais"]["notification"] == 4.0 and p["delais_resserres"] == ["notification"]
    for bad in ({"delais": {"notification": 12}}, {"delais": {"inconnue": 1}}, {"delais": {"point_36h": True}},
                {"fuseau": "Mars/Olympus"}, {"imminence_pct": 90}, {"x": 1}):
        with pytest.raises(ValueError):
            valider_parametres(bad)


def test_lecture_jamais_devinee():
    lignes = [inc("A", 1), inc("A", 2), {"reference": "", "detection": iso(T0)},
              inc("B", 1, detection="2027-01-10"), inc("C", 1, qualification="grave"),
              inc("D", 1, notification_initiale=iso(T0 - timedelta(hours=5))),     # notifié avant la détection
              inc("E", -3), inc("F", 2, notification_initiale="hier")]
    ok, ill, doubles = lire_incidents(lignes + [inc("H", 1)], P, T0)
    assert [i["reference"] for i in ok] == ["H"] and ill == 6 and doubles == ["A"]   # doublon : aucune ligne retenue
    # sans fuseau : celui de la configuration
    naif = [{"reference": "G", "detection": "2027-01-10T07:00:00", "qualification": "majeur"}]
    ok, _, _ = lire_incidents(naif, valider_parametres({"fuseau": "Africa/Porto-Novo"}), T0)
    assert ok[0]["detection"] == datetime(2027, 1, 10, 6, 0, tzinfo=timezone.utc)
    # sans fuseau déclaré, une heure sans fuseau n'est jamais supposée en UTC
    ok, ill, _ = lire_incidents(naif, P, T0)
    assert ok == [] and ill == 1
    # heure ambiguë d'un changement d'heure : rejetée
    amb = [{"reference": "H", "detection": "2026-10-25T02:30:00", "qualification": "majeur"}]
    assert lire_incidents(amb, valider_parametres({"fuseau": "Europe/Paris"}), T0)[0] == []


def test_notification_en_retard_imminente_et_tardive():
    r = analyser([inc("I1", 11)], P, T0)
    a = next(a for a in r["anomalies"] if a["regle"] == "notification_en_retard")
    assert a["gravite"] == "critique" and "1 h" in a["explication"] and a["cle"] == "etape:i1:notification:retard"
    r = analyser([inc("I1", 8)], P, T0)                            # reste 2 h sur 10 : imminent (25 %)
    assert "etape_imminente" in regles(r) and r["compteurs"]["majeurs_ouverts"] == 1
    r = analyser([inc("I1", 5)], P, T0)                            # reste 5 h : rien
    assert regles(r) == [] and r["prochaine_echeance"] == iso(T0 + timedelta(hours=5))
    r = analyser([inc("I1", 20, notification_initiale=iso(T0 - timedelta(hours=8)))], P, T0)   # faite à +12 h
    assert "etape_tardive" in regles(r) and "2 h" in next(a for a in r["anomalies"]
                                                         if a["regle"] == "etape_tardive")["explication"]


def test_etapes_suivantes_et_points_de_depart():
    # point à 36 h compté depuis la détection ; rapport détaillé 72 h après la notification
    r = analyser([inc("I2", 40, notification_initiale=iso(T0 - timedelta(hours=38)))], P, T0)
    et = {e["etape"]: e for e in r["incidents"][0]["etapes"]}
    assert et["point_36h"]["etat"] == "en_retard" and et["rapport_detaille"]["etat"] == "a_faire"
    assert et["rapport_detaille"]["echeance"] == iso(T0 - timedelta(hours=38) + timedelta(hours=72))
    assert et["post_incident"]["etat"] == "en_attente_du_depart"
    assert r["compteurs"]["etapes_en_retard"] == 1
    # post-incident : 30 jours après le rapport détaillé
    r = analyser([inc("I3", 24 * 40, notification_initiale=iso(T0 - timedelta(days=39, hours=20)),
                      point_36h=iso(T0 - timedelta(days=39)), rapport_detaille=iso(T0 - timedelta(days=37)))], P, T0)
    a = next(a for a in r["anomalies"] if a["regle"] == "etape_en_retard")
    assert a["objet"] == "i3:post_incident" and "7 jours" in a["explication"]
    # délai resserré par la banque : cité comme délai interne
    r = analyser([inc("I1", 5)], valider_parametres({"delais": {"notification": 4}}), T0)
    assert "délai interne" in next(a for a in r["anomalies"] if a["regle"] == "notification_en_retard")["explication"]


def test_a_qualifier_et_non_majeur():
    r = analyser([inc("Q", 6, q="a_qualifier")], P, T0)
    assert "qualification_en_attente" in regles(r)
    assert analyser([inc("Q", 3, q="a_qualifier")], P, T0)["anomalies"] == []
    r = analyser([inc("Q", 12, q="a_qualifier")], P, T0)
    assert "dépassée de 2 h" in r["anomalies"][0]["explication"]
    assert analyser([inc("N", 50, q="non_majeur")], P, T0)["anomalies"] == []


def test_cemac_et_registre():
    r = analyser([inc("I1", 11)], P, T0, "cemac")
    assert not r["applicable"] and r["anomalies"] == []
    r = analyser([], P, T0, source=False)
    assert regles(r) == ["donnee_manquante"] and r["anomalies"][0]["lecture_complete"] is False


class _C:
    def __init__(self, f):
        self.cfg, self.ops, self.filiale = {"actif": True}, {"i": {"capacite": "securite.cyberincidents"}}, f


class _R:
    def __init__(self, lignes, casse=False):
        self.connectors, self.lignes, self.casse = {"c": _C(None)}, lignes, casse

    def filiale_de(self, c):
        return c.filiale

    async def call_meta(self, cid, op, params, user):
        if self.casse:
            raise TimeoutError("x")
        assert user["roles"] == ["sovra-admin"] and "depuis" in params
        return self.lignes, {}


def test_executer_et_dossier():
    async def zu(f):
        return "umoa"
    r = asyncio.run(Cyberincidents({}).executer(_R([inc("I1", 11)]), None, T0, zone_de=zu))
    a = next(a for a in r["anomalies"] if a["regle"] == "notification_en_retard")
    assert a["cle"] == "umoa:etape:i1:notification:retard"
    d = donnees_cyberincident({**a, "libelle": "x"})
    assert d["regle"] == "notification_en_retard" and d["reference_anomalie"] == a["cle"]
    r = asyncio.run(Cyberincidents({}).executer(_R([], casse=True), None, T0, zone_de=zu))
    assert any(a.get("objet") == "lecture_partielle" for a in r["anomalies"]) and r["erreurs"]


def test_demo():
    assert generer_demo(T0, "cemac") == []
    r = analyser(generer_demo(T0), P, T0)
    rs = set(regles(r))
    assert {"etape_en_retard", "qualification_en_attente"} <= rs and r["compteurs"]["a_qualifier"] == 1


def test_corrections_relecture():
    from app.cyberincidents import _duree
    # imminence puis retard : même objet (un dossier ouvert couvre les deux), clés distinctes (un dossier
    # d'imminence clos n'empêche pas l'ouverture du retard)
    a1 = next(a for a in analyser([inc("I1", 8)], P, T0)["anomalies"] if a["regle"] == "etape_imminente")
    a2 = next(a for a in analyser([inc("I1", 11)], P, T0)["anomalies"] if a["regle"] == "notification_en_retard")
    assert a1["objet"] == a2["objet"] and a1["cle"] != a2["cle"]
    # « à qualifier » mais notifié : suivi comme majeur
    r = analyser([inc("Q", 40, q="a_qualifier", notification_initiale=iso(T0 - timedelta(hours=35)))], P, T0)
    assert "etape_en_retard" in regles(r) and "suivi comme majeur" in r["anomalies"][0]["explication"]
    assert r["compteurs"]["a_qualifier"] == 0
    # objets distincts par étape même pour une référence longue
    ref = "X" * 78
    r = analyser([inc(ref, 24 * 40, notification_initiale=iso(T0 - timedelta(days=39, hours=20)))], P, T0)
    objets = [a["objet"] for a in r["anomalies"] if a["regle"] == "etape_en_retard"]
    assert len(objets) == len(set(objets)) >= 2
    assert lire_incidents([inc("Y" * 81, 1)], P, T0)[1] == 1           # référence trop longue : écartée
    # étape antérieure à son point de départ : écartée
    assert lire_incidents([inc("R", 20, notification_initiale=iso(T0 - timedelta(hours=10)),
                                rapport_detaille=iso(T0 - timedelta(hours=12)))], P, T0)[1] == 1
    # notification en retard : le rapport détaillé part de l'échéance de la notification (lecture stricte)
    r = analyser([inc("S", 100)], P, T0)
    et = {e["etape"]: e for e in r["incidents"][0]["etapes"]}
    assert et["rapport_detaille"]["echeance"] == iso(T0 - timedelta(hours=100) + timedelta(hours=10 + 72))
    assert et["rapport_detaille"]["etat"] == "en_retard"
    # ligne illisible : gravité élevée ; durées
    assert REGLES["ligne_illisible"][1] == "elevee"
    assert _duree(1.995) == "2 h" and _duree(47.999) == "48 h" and _duree(0.5) == "30 min"
    # fuseau propre à une filiale
    p = valider_parametres({"fuseaux": {"BJ": "Africa/Porto-Novo"}})
    naif = [{"reference": "B", "detection": "2027-01-10T07:00:00", "qualification": "majeur"}]
    assert analyser(naif, p, T0, filiale="BJ")["incidents"] and not analyser(naif, p, T0, filiale="CI")["incidents"]
