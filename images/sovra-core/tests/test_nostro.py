"""Rapprochement des comptes correspondants (nostro) : relevés MT940 / camt.053, appariement, suspens, preuve de solde."""
import asyncio
import random
from datetime import date, timedelta

import pytest

from app import nostro as N
from app.connectors.swift import releves_mt, releves_mx
from app.controle_comptable import ControleComptable, CONFIG_DEMO, controler_balance, PARAMETRES, generer_demo

AUJ = date(2026, 12, 28)
DEBUT = AUJ - timedelta(days=31)
CFG = N.valider_comptes([{"compte_releve": "CI93-CORR-0001", "compte": "1120", "devise": "XOF",
                          "correspondant": "Correspondant A"}])[0]


def run(c):
    return asyncio.run(c)


MT940 = """{1:F01BANQCIABXXXX0000000000}{2:O9401200261210CORRSNDAXXXX00000000002612101200N}{4:
:20:STMT1210
:25:CI93-CORR-0001
:28C:00245/1
:60F:C261209XOF100000000,
:61:2612101210C5000000,NTRFVIR8834120//CORR998
Virement recu
:86:Ordre client A
:61:2612101210D35000,NCHGNONREF//CORR999
:61:2612101210RD1000000,NTRFREV001//CORR1000
:62F:C261210XOF105965000,
-}"""

CAMT = """<?xml version="1.0"?><Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.08"><BkToCstmrStmt>
<GrpHdr><MsgId>M1</MsgId></GrpHdr><Stmt><Id>ST-1211</Id><ElctrncSeqNb>246</ElctrncSeqNb>
<Acct><Id><Othr><Id>CI93-CORR-0001</Id></Othr></Id><Ccy>XOF</Ccy></Acct>
<Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp><Amt Ccy="XOF">105965000</Amt><CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2026-12-11</Dt></Dt></Bal>
<Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp><Amt Ccy="XOF">103965000</Amt><CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2026-12-11</Dt></Dt></Bal>
<Ntry><Amt Ccy="XOF">2000000</Amt><CdtDbtInd>DBIT</CdtDbtInd><Sts><Cd>BOOK</Cd></Sts><BookgDt><Dt>2026-12-11</Dt></BookgDt>
<AcctSvcrRef>CORR1001</AcctSvcrRef><NtryDtls><TxDtls><Refs><EndToEndId>TRF7712093</EndToEndId></Refs></TxDtls></NtryDtls></Ntry>
<Ntry><Amt Ccy="XOF">9000000</Amt><CdtDbtInd>CRDT</CdtDbtInd><Sts><Cd>PDNG</Cd></Sts><BookgDt><Dt>2026-12-11</Dt></BookgDt></Ntry>
</Stmt></BkToCstmrStmt></Document>"""


def test_lecture_des_releves_mt940_et_camt053():
    r = releves_mt(MT940)
    mv = [x for x in r if x["nature"] == "mouvement"]
    assert [x["nature"] for x in r][0] == "solde_ouverture" and r[-1]["nature"] == "solde_cloture"
    assert r[0]["montant"] == 100_000_000 and r[-1]["montant"] == 105_965_000 and r[0]["devise"] == "XOF"
    assert mv[0]["reference"] == "VIR8834120" and mv[0]["reference_banque"] == "CORR998" and mv[0]["sens"] == "credit"
    assert "Ordre client A" in mv[0]["motif"] and mv[0]["devise"] == "XOF"
    assert mv[1]["reference"] is None and mv[1]["sens"] == "debit"            # NONREF
    assert mv[2]["contrepassation"] and mv[2]["sens"] == "debit"              # RD : contrepassation d'un débit
    c = releves_mx(CAMT)
    assert [x["nature"] for x in c] == ["solde_ouverture", "solde_cloture", "mouvement"]   # PDNG écarté
    assert c[2]["reference"] == "TRF7712093" and c[2]["sens"] == "debit" and c[2]["releve"] == "ST-1211"
    # contrepassation : effet inverse ; le relevé MT940 est cohérent (100 M + 5 M − 35 000 + 1 M = 105 965 000)
    mvts, soldes, _, _ = N._mouvements(r, CFG)
    assert [m["sens"] for m in mvts] == ["credit", "debit", "credit"]
    constats, _ = N._controle_releves(soldes, mvts, CFG, date(2026, 12, 12), DEBUT)
    assert not constats


def ec(eid, j, debit=0, credit=0, lib="", qui="u1", compte="1120"):
    return {"ecriture_id": eid, "piece": f"P{eid}", "date": str(j), "compte": compte, "debit": debit, "credit": credit,
            "devise": "XOF", "libelle": lib, "saisi_par": qui, "valide_par": "u2"}


def mvt(j, montant, sens, ref=None, banque=None, motif="", releve="R1"):
    return {"nature": "mouvement", "compte": "CI93-CORR-0001", "date": str(j), "montant": montant, "sens": sens,
            "reference": ref, "reference_banque": banque, "motif": motif, "devise": "XOF", "releve": releve, "sequence": "1"}


def test_appariement_reference_montant_date_ambigu_ecart_doublon():
    j = AUJ - timedelta(days=15)
    rel = [mvt(j, 5_000_000, "credit", "VIR8834120"),                     # référence → rapproché
           mvt(j, 2_000_000, "debit", banque="X1"),                         # montant et date, candidat unique
           mvt(j, 750_000, "debit", banque="X2"), mvt(j, 750_000, "debit", banque="X3"),   # ambigus : jamais au hasard
           mvt(j, 7_205_000, "credit", "VIR5550001"),                       # écart de montant
           mvt(j, 3_150_000, "debit", "TRF7712093")]                        # doublon au journal
    jr = [ec("E1", j, debit=5_000_000, lib="Virement VIR8834120"), ec("E2", j + timedelta(days=1), credit=2_000_000),
          ec("E3", j, credit=750_000), ec("E4", j, credit=750_000),
          ec("E5", j, debit=7_250_000, lib="VIR5550001", qui="k.yao"),
          ec("E6", j, credit=3_150_000, lib="TRF7712093", qui="a"), ec("E7", j, credit=3_150_000, lib="TRF7712093", qui="b"),
          ec("E8", j, debit=99, compte="2510")]                             # autre compte : ignoré
    r = N.rapprocher(rel, jr, CFG, AUJ, DEBUT)
    s = r["synthese"]
    assert s["rapproches"] == 3 and s["par_reference"] == 2 and s["par_montant_date"] == 1
    assert s["ecarts_montant"] == 1 and s["doublons"] == 1 and s["ecritures"] == 7
    regles = sorted(a["regle"] for a in r["anomalies"])
    assert regles.count("nostro_suspens_releve") == 2 and regles.count("nostro_suspens_livre") == 2
    ec_m = next(a for a in r["anomalies"] if a["regle"] == "nostro_ecart_montant")
    assert ec_m["montant"] == 45_000 and "k.yao" in ec_m["mis_en_cause"]
    dbl = next(a for a in r["anomalies"] if a["regle"] == "nostro_doublon")
    assert set(dbl["ecritures"]) == {"E6", "E7"} and {"a", "b"} <= set(dbl["mis_en_cause"])
    assert "plusieurs écritures candidates" in next(a["texte"] for a in r["anomalies"]
                                                   if a["regle"] == "nostro_suspens_releve")
    assert len({a["cle"] for a in r["anomalies"]}) == len(r["anomalies"])


def test_suspens_recents_et_bord_de_fenetre_non_signales():
    rel = [mvt(AUJ - timedelta(days=2), 1_000, "debit", banque="Z1"),        # trop récent (suspens_jours = 5)
           mvt(DEBUT + timedelta(days=1), 2_000, "debit", banque="Z2"),      # contrepartie possible hors fenêtre
           mvt(AUJ - timedelta(days=10), 3_000, "debit", banque="Z3")]
    r = N.rapprocher(rel, [], CFG, AUJ, DEBUT)
    assert [a["montant"] for a in r["anomalies"] if a["regle"] == "nostro_suspens_releve"] == [3_000]
    assert r["synthese"]["suspens_releve"]["nombre"] == 3


def _solde(nature, j, m, releve):
    return {"nature": nature, "compte": "CI93-CORR-0001", "date": str(j), "montant": m, "devise": "XOF",
            "releve": releve, "sequence": "1"}


def test_preuve_de_solde_expliquee_puis_non_expliquee():
    fin = date(2026, 11, 30)
    debut = date(2026, 11, 20)
    rel = [_solde("solde_ouverture", fin, 1_000_000, "R30"), mvt(fin, 35_000, "debit", banque="F1", releve="R30"),
           _solde("solde_cloture", fin, 965_000, "R30")]
    # au journal : 200 000 au débit le 30 (crédit attendu, pas encore reçu), et les frais passés le 2 décembre
    jr = [ec("A", fin, debit=200_000, lib="VIR4400112"), ec("B", fin + timedelta(days=2), credit=35_000)]
    bal = [{"compte": "1120", "solde_debiteur": 1_200_000, "solde_crediteur": 0}]
    r = N.rapprocher(rel, jr, CFG, AUJ, debut, bal, fin)
    p = r["synthese"]["preuve"]
    # 1 200 000 = 965 000 − (−35 000) + 200 000 : expliqué (les frais rapprochés après la fin du mois comptent)
    assert p["faite"] and p["ecart_non_explique"] == 0 and p["suspens_releve"] == -35_000 and p["suspens_livre"] == 200_000
    assert not [a for a in r["anomalies"] if a["regle"] == "nostro_ecart_solde"]
    bal = [{"compte": "1120", "solde_debiteur": 1_250_000, "solde_crediteur": 0}]
    r = N.rapprocher(rel, jr, CFG, AUJ, debut, bal, fin)
    a = next(a for a in r["anomalies"] if a["regle"] == "nostro_ecart_solde")
    assert a["montant"] == 50_000
    assert not N.rapprocher(rel, jr, CFG, AUJ, debut, None, fin)["synthese"]["preuve"]["faite"]
    assert "absent" in N.rapprocher(rel, jr, CFG, AUJ, debut, [], fin)["synthese"]["preuve"]["raison"]


def test_releves_incoherents_manquants_ou_en_retard():
    j1, j2 = AUJ - timedelta(days=12), AUJ - timedelta(days=11)
    rel = [_solde("solde_ouverture", j1, 100, "R1"), mvt(j1, 10, "credit", banque="B1", releve="R1"),
           _solde("solde_cloture", j1, 115, "R1"),                          # 100 + 10 ≠ 115 : incohérent
           _solde("solde_ouverture", j2, 200, "R2"), _solde("solde_cloture", j2, 200, "R2")]   # 200 ≠ 115 : rupture
    r = N.rapprocher(rel, [ec("X", j1, debit=10)], CFG, AUJ, DEBUT)
    textes = [a["texte"] for a in r["anomalies"] if a["regle"] == "nostro_releve_incomplet"]
    assert any("incohérent" in t for t in textes) and any("manque" in t for t in textes) and any("retard" in t for t in textes)
    vide = N.rapprocher([], [], CFG, AUJ, DEBUT)
    assert any("aucun relevé" in a["texte"] for a in vide["anomalies"])


def test_deux_frais_identiques_restent_deux_et_un_releve_livre_en_mt940_et_camt_compte_une_fois():
    j = AUJ - timedelta(days=9)
    frais = mvt(j, 35_000, "debit", motif="Frais")
    r = N.rapprocher([frais, dict(frais), {**frais, "devise": "EUR"}], [], CFG, AUJ, DEBUT)
    assert r["synthese"]["mouvements"] == 2 and r["synthese"]["lignes_ecartees"] == 1
    assert len({a["cle"] for a in r["anomalies"] if a["regle"] == "nostro_suspens_releve"}) == 2
    # le même relevé du 10/12, en MT940 (fichier a.fin) et en camt.053 (fichier b.xml) : compté une fois
    mt = [dict(x, fichier="a.fin") for x in releves_mt(MT940)]
    mx = []
    for x in mt:
        y = dict(x, fichier="b.xml", releve="ST-1210", sequence="245", type="camt.053", lot=0)
        mx.append(y)
    jr = [ec("E1", date(2026, 12, 10), debit=5_000_000, lib="VIR8834120")]
    r = N.rapprocher(mt + mx, jr, CFG, date(2026, 12, 12), DEBUT)
    assert r["synthese"]["mouvements"] == 3 and r["synthese"]["releves"] == 1 and r["synthese"]["rapproches"] == 1
    assert not [a for a in r["anomalies"] if a["regle"] == "nostro_releve_incomplet"]


def test_jetons_non_discriminants_et_dates_ignores():
    j = AUJ - timedelta(days=12)
    rel = [mvt(j, 1_000_000, "credit", "VIR001234", motif="Loyer 122026 2026-12-16"),
           mvt(j, 1_000_000, "credit", "VIR001235", motif="Loyer 122026 2026-12-16")]
    jr = [ec("E1", j, debit=1_000_000, lib="VIR001235 loyer 122026"), ec("E2", j, debit=1_000_000, lib="VIR001234 loyer 122026")]
    r = N.rapprocher(rel, jr, CFG, AUJ, DEBUT)
    s = r["synthese"]
    assert s["rapproches"] == 2 and s["doublons"] == 0
    assert not [a for a in r["anomalies"] if a["regle"] != "nostro_releve_incomplet"]
    assert N._jetons("Loyer 122026 du 2026-12-16 réf 261216") == set()
    # une seule écriture de montant différent ne devient pas un « écart » par un jeton partagé non discriminant
    rel = [mvt(j, 500_000, "debit", motif="Client 77881234"), mvt(j, 900_000, "debit", motif="Client 77881234")]
    r = N.rapprocher(rel, [ec("E3", j, credit=600_000, lib="Client 77881234")], CFG, AUJ, DEBUT)
    assert r["synthese"]["ecarts_montant"] == 0


def test_comptes_compares_strictement():
    j = AUJ - timedelta(days=12)
    autre = dict(mvt(j, 1_000, "debit", banque="Q1"), compte="CI93-CORR-00012")       # autre compte, même début
    bic = dict(mvt(j, 2_000, "debit", banque="Q2"), compte="CORRSNDA/CI93CORR0001")    # forme BIC/compte : retenue
    r = N.rapprocher([autre, bic], [ec("E1", j, credit=5, compte="112099")], CFG, AUJ, DEBUT)
    assert r["synthese"]["mouvements"] == 1 and r["synthese"]["ecritures"] == 0


def test_contrepassation_camt_garde_le_sens_indique():
    camt = CAMT.replace("<Sts><Cd>BOOK</Cd></Sts>", "<RvslInd>true</RvslInd><Sts><Cd>BOOK</Cd></Sts>")
    mv = [x for x in releves_mx(camt) if x["nature"] == "mouvement"]
    assert mv[0]["annulation"] and not mv[0]["contrepassation"]
    mvts, soldes, _, _ = N._mouvements(releves_mx(camt), CFG)
    assert mvts[0]["sens"] == "debit"
    assert not N._controle_releves(soldes, mvts, CFG, date(2026, 12, 12), DEBUT)[0]


def test_mt940_date_d_entree_pages_et_export_sans_enveloppe():
    corps = (":20:STMT\n:25:CI93-CORR-0001\n:28C:00245/1\n:60F:C261130XOF1000,\n"
             ":61:2611281201D500,NTRFREF0001//B1\n:62F:C261201XOF500,\n-")
    r = releves_mt(corps)                                         # export e-banking : pas d'enveloppe {1:}{2:}{4:
    mv = [x for x in r if x["nature"] == "mouvement"][0]
    assert mv["date"] == "2026-12-01" and mv["date_valeur"] == "2026-11-28"
    from app.connectors.swift import _date_entree
    assert _date_entree("2026-12-31", "0102") == "2027-01-02" and _date_entree("2027-01-01", "1231") == "2026-12-31"
    # 11 pages le même jour : tri numérique des pages, seules les clôtures finales comptent
    pages = []
    for k in range(1, 12):
        pages += [{"nature": "solde_ouverture", "compte": "CI93-CORR-0001", "date": "2026-12-10", "montant": 1000 + 100 * (k - 1),
                   "devise": "XOF", "fichier": "p.fin", "lot": k, "numero": 245, "page": k, "intermediaire": k > 1,
                   "releve": "R1", "sequence": "1"},
                  mvt(date(2026, 12, 10), 100, "credit", banque=f"P{k}") | {"fichier": "p.fin", "lot": k, "numero": 245, "page": k},
                  {"nature": "solde_cloture", "compte": "CI93-CORR-0001", "date": "2026-12-10", "montant": 1000 + 100 * k,
                   "devise": "XOF", "fichier": "p.fin", "lot": k, "numero": 245, "page": k, "intermediaire": k < 11,
                   "releve": "R1", "sequence": "1"}]
    mvts, soldes, _, _ = N._mouvements(pages, CFG)
    constats, finals = N._controle_releves(soldes, mvts, CFG, date(2026, 12, 11), DEBUT)
    assert not constats and len(finals) == 1 and finals[0]["solde_cloture"]["montant"] == 2100


def test_marqueur_illisible_conserve_par_le_filtre_de_periode(tmp_path):
    from app.connectors.files import FilesDriver
    (tmp_path / "bon.fin").write_text(MT940, encoding="latin-1")
    (tmp_path / "casse.xml").write_text("<Document><BkToCstmrStmt><Stmt>", encoding="utf-8")
    (tmp_path / "pacs.xml").write_text("<Document><FIToFICstmrCdtTrf/></Document>", encoding="utf-8")
    drv = FilesDriver({"connexion": {"type": "local", "chemin": str(tmp_path)}})
    op = {"motif": "*.*", "format": {"type": "iso20022", "releves": True}, "max_lignes": 100,
          "filtres": {"date": {"parametre": "depuis", "operateur": "depuis"}}}
    recs = drv._run({**op, "motif": "*.xml"}, {"depuis": "2026-01-01"})
    assert [r["nature"] for r in recs] == ["illisible"] and recs[0]["releve"] == "casse.xml"


def test_cles_stables_et_retards():
    a1 = N.rapprocher([], [], CFG, AUJ, DEBUT)["anomalies"]
    a2 = N.rapprocher([], [], CFG, AUJ + timedelta(days=1), DEBUT + timedelta(days=1))["anomalies"]
    assert [a["cle"] for a in a1] == [a["cle"] for a in a2]          # « aucun relevé » : un seul dossier, pas un par jour
    # un mouvement à valeur ou date future ne masque pas un retard
    futur = mvt(AUJ + timedelta(days=3), 10, "credit", banque="F")
    vieux = _solde("solde_cloture", AUJ - timedelta(days=10), 10, "R")
    assert any("retard" in a["texte"] for a in N.rapprocher([futur, vieux], [], CFG, AUJ, DEBUT)["anomalies"])


def test_preuve_coupure_par_cote_balance_en_contre_valeur_et_bord_de_fenetre():
    fin = date(2026, 11, 30)
    # clôture du vendredi 28 ; mouvement du samedi 29 apparié à une écriture du 29 : expliqué
    rel = [_solde("solde_ouverture", date(2026, 11, 28), 1000, "R28"), _solde("solde_cloture", date(2026, 11, 28), 1000, "R28"),
           mvt(date(2026, 11, 29), 500, "credit", "VIR5500001", releve="R29")]
    jr = [ec("A", date(2026, 11, 29), debit=500, lib="VIR5500001")]
    bal = [{"compte": "1120", "solde_debiteur": 1500, "solde_crediteur": 0, "devise": "XOF"}]
    p = N.rapprocher(rel, jr, CFG, AUJ, date(2026, 11, 10), bal, fin)["synthese"]["preuve"]
    assert p["faite"] and p["ecart_non_explique"] == 0 and p["date_releve"] == "2026-11-28"
    eur = {**CFG, "devise": "EUR"}
    rel_e = [dict(x, devise="EUR") for x in rel]
    p = N.rapprocher(rel_e, [dict(e, devise="EUR") for e in jr], eur, AUJ, date(2026, 11, 10), bal, fin)["synthese"]["preuve"]
    assert not p["faite"] and "contre-valeur" in p["raison"]
    # mouvement au bord de la fenêtre (contrepartie lue avant) : écart incertain, pas de dossier critique
    rel2 = rel + [mvt(date(2026, 11, 11), 500, "debit", banque="EDGE")]
    bal2 = [{"compte": "1120", "solde_debiteur": 1500, "solde_crediteur": 0}]
    r = N.rapprocher([x for x in rel2], jr, CFG, AUJ, date(2026, 11, 10), bal2, fin)
    assert r["synthese"]["preuve"]["incertain"] == 500
    assert not [a for a in r["anomalies"] if a["regle"] == "nostro_ecart_solde"]


@pytest.mark.parametrize("bad", [
    [{"compte_releve": "X", "compte": 1120}], [{"compte_releve": "", "compte": "1120"}],
    [{"compte_releve": "X", "compte": "1120", "devise": "xof"}], [{"compte_releve": "X", "compte": "1120", "inconnu": 1}],
    [{"compte_releve": "X", "compte": "1120", "tolerance_jours": 40}],
    [{"compte_releve": "X", "compte": "1120"}, {"compte_releve": "x", "compte": "1121"}], "pas une liste",
])
def test_configuration_refusee(bad):
    with pytest.raises(ValueError):
        ControleComptable({"nostro": bad})


class _Conn:
    def __init__(self, cap, lignes, mode="sql", plafond=200, tranches=None):
        spec = {"capacite": cap, "max_lignes": plafond, **({"tranches_jours": tranches} if tranches else {})}
        self.cfg, self.ops, self.lignes = {"actif": True, "mode": mode}, {"op": spec}, lignes


class _Reg:
    def __init__(self, conns):
        self.connectors, self.appels = conns, []

    def filiale_de(self, c):
        return None

    async def call_meta(self, cid, op, params, user):
        self.appels.append((cid, dict(params)))
        ls = self.connectors[cid].lignes
        return (ls(params) if callable(ls) else ls), {}


def test_controle_complet_avec_nostro_et_preuve():
    auj = date.today()
    j = auj - timedelta(days=10)
    rel = [mvt(j, 5_000_000, "credit", "VIR8834120"), mvt(j, 4_800_000, "debit", "SWFX99812")]
    jr = [ec("E1", j, debit=5_000_000, lib="VIR8834120"), ec("E1b", j, credit=5_000_000, lib="VIR8834120", compte="2510")]
    reg = _Reg({"jr": _Conn("comptabilite.ecritures", jr), "sw": _Conn("tresorerie.releves", rel)})
    cc = ControleComptable({"nostro": [{"compte_releve": "CI93-CORR-0001", "compte": "1120", "devise": "XOF",
                                        "responsables": ["t.kone"]}], "responsables_comptes": {"11": ["m.diop"]}})
    r = run(cc.executer(reg))
    assert r["nostro"][0]["rapproches"] == 1 and r["regles"]["nostro_suspens_releve"]["active"]
    a = next(a for a in r["anomalies"] if a["regle"] == "nostro_suspens_releve")
    assert a["lecture_complete"] and {"t.kone", "m.diop"} <= set(a["mis_en_cause"]) and a["gravite"] == "elevee"
    assert ("sw", {"depuis": str(auj - timedelta(days=31))}) in reg.appels
    # relevés tronqués : rien d'ouvert automatiquement
    reg = _Reg({"jr": _Conn("comptabilite.ecritures", jr), "sw": _Conn("tresorerie.releves", rel, plafond=2)})
    r = run(cc.executer(reg))
    assert all(not a["lecture_complete"] for a in r["anomalies"] if a["regle"].startswith("nostro"))
    # comptes déclarés sans relevé lisible : signalé
    r = run(ControleComptable({"nostro": CONFIG_DEMO["nostro"]}).executer(_Reg({"jr": _Conn("comptabilite.ecritures", jr)})))
    assert any("aucun relevé" in e for e in r["erreurs"])
    assert not run(ControleComptable().executer(_Reg({"jr": _Conn("comptabilite.ecritures", jr)})))["nostro"]


def test_lecture_par_tranches_sans_double_compte():
    auj = date.today()
    lignes = [{"ecriture_id": f"E{k}", "piece": f"P{k}", "date": str(auj - timedelta(days=k)), "compte": "601",
               "debit": 1000 + k, "credit": 0, "devise": "XOF", "date_saisie": str(auj - timedelta(days=max(k - 3, 0))),
               "saisi_par": "a", "valide_par": "b", "inutile": "x" * 50} for k in range(0, 31)]

    def sql(params):       # comme la requête : date de saisie OU date comptable dans [du, au]
        return [x for x in lignes if params["du"] <= x["date"] <= params["au"]
                or params["du"] <= x["date_saisie"][:10] <= params["au"]]
    cc = ControleComptable()
    reg = _Reg({"jr": _Conn("comptabilite.ecritures", sql, tranches=7)})
    ls, tronque = run(cc._lire_journal(reg, "jr", "op", reg.connectors["jr"].ops["op"], {}, auj - timedelta(days=31),
                                       auj, False))
    assert len(ls) == 31 and len({x["ecriture_id"] for x in ls}) == 31 and not tronque
    assert "inutile" not in ls[0]                                    # lignes réduites aux champs utiles
    assert len(reg.appels) == 5 and all("du" in p and "au" in p for _, p in reg.appels)
    reg = _Reg({"jr": _Conn("comptabilite.ecritures", sql, tranches=7, plafond=5)})
    assert run(cc._lire_journal(reg, "jr", "op", reg.connectors["jr"].ops["op"], {}, auj - timedelta(days=31), auj,
                                False))[1]
    # connecteur qui ignore du / au : chaque écriture n'est gardée qu'une fois
    reg = _Reg({"jr": _Conn("comptabilite.ecritures", lignes, tranches=7, plafond=10_000)})
    ls, _ = run(cc._lire_journal(reg, "jr", "op", reg.connectors["jr"].ops["op"], {}, auj - timedelta(days=31), auj, False))
    assert len(ls) == 31


def test_responsable_du_compte_mis_en_cause_sur_la_balance():
    p = {**PARAMETRES, "comptes_attente": ["47"], "responsables_comptes": {"47": ["k.yao"], "4710": ["a.diallo"]}}
    r = controler_balance([{"compte": "4710", "solde_debiteur": 10, "solde_crediteur": 0},
                           {"compte": "2510", "solde_debiteur": 0, "solde_crediteur": 10}], p, "s", "2026-11")
    assert next(a for a in r["anomalies"] if a["regle"] == "attente_a_apurer")["mis_en_cause"] == ["a.diallo"]
    with pytest.raises(ValueError):
        ControleComptable({"responsables_comptes": {47: ["x"]}})


@pytest.mark.parametrize("auj", [date(2026, 12, 28) + timedelta(days=k) for k in range(0, 160)])
def test_demonstration_coherente_tous_les_jours(auj):
    """Fin et début de mois, week-ends : preuve de solde faite et expliquée, mêmes anomalies voulues."""
    from app.etats import generer_balance
    rel = N.generer_releves_demo(auj)
    jr = generer_demo(auj, random.Random(3))
    cfg = N.valider_comptes(CONFIG_DEMO["nostro"])[0]
    fin = auj.replace(day=1) - timedelta(days=1)
    bal = generer_balance(fin.strftime("%Y-%m"), auj)
    assert abs(sum(b["solde_debiteur"] - b["solde_crediteur"] for b in bal)) < 1       # balance toujours équilibrée
    from app.feries import Calendrier
    r = N.rapprocher(rel, jr, cfg, auj, auj - timedelta(days=31), bal, fin, cal=Calendrier("CI"))
    p = r["synthese"]["preuve"]
    assert p["faite"] and p["ecart_non_explique"] == 0, p
    assert r["synthese"]["par_lot"] == 1 and r["synthese"]["ecritures_en_lot"] == 3
    assert sorted(a["regle"] for a in r["anomalies"]) == [
        "nostro_doublon", "nostro_ecart_montant", "nostro_suspens_livre", "nostro_suspens_releve", "nostro_suspens_releve"]


def test_lecture_par_tranches_dates_illisibles_et_identifiant_par_piece():
    auj = date.today()
    j = str(auj - timedelta(days=3))
    lignes = [{"ecriture_id": "PIECE-9", "piece": "P9", "date": j, "compte": "601", "debit": 500, "credit": 0},
              {"ecriture_id": "PIECE-9", "piece": "P9", "date": j, "compte": "401", "debit": 0, "credit": 500},
              {"ecriture_id": "X1", "piece": "PX", "date": "15/12/2026", "compte": "601", "debit": 1, "credit": 0}]
    cc = ControleComptable()
    reg = _Reg({"jr": _Conn("comptabilite.ecritures", lignes, tranches=7, plafond=10_000)})
    ls, _ = run(cc._lire_journal(reg, "jr", "op", reg.connectors["jr"].ops["op"], {}, auj - timedelta(days=31), auj, False))
    assert len(ls) == 3                       # identifiant par pièce : les deux lignes ; date illisible : gardée une fois


def test_compte_rattache_a_sa_filiale():
    from app import groupe
    auj = date.today()
    j = auj - timedelta(days=10)

    class Reg(_Reg):
        def filiale_de(self, c):
            return c.cfg.get("filiale")
    ca = _Conn("tresorerie.releves", [mvt(j, 100, "debit", banque="A1")])
    ca.cfg["filiale"] = "A"
    jb = _Conn("comptabilite.ecritures", [ec("B1", j, credit=100)])
    jb.cfg["filiale"] = "B"
    sb = _Conn("tresorerie.releves", [dict(mvt(j, 7, "debit", banque="Z"), compte="AUTRE")])
    sb.cfg["filiale"] = "B"
    cc = ControleComptable({"nostro": [{"compte_releve": "CI93-CORR-0001", "compte": "1120"}]})
    actif = groupe.actif
    groupe.actif = lambda: True
    try:
        r = run(cc.executer(Reg({"sa": ca, "jb": jb, "sb": sb})))
    finally:
        groupe.actif = actif
    assert [x["filiale"] for x in r["nostro"]] == ["A"]          # la filiale B n'a pas ce correspondant
    assert all(a.get("filiale") == "A" for a in r["anomalies"] if a["regle"].startswith("nostro"))


def test_appariement_rapide_sur_gros_volumes():
    import time
    j0 = AUJ - timedelta(days=20)
    n = 8000
    rel = [mvt(j0 + timedelta(days=k % 15), 1000 + k, "credit", f"VIR{k:07d}") for k in range(n)]
    jr = [ec(f"E{k}", j0 + timedelta(days=k % 15), debit=1000 + k, lib=f"VIR{k:07d}") for k in range(n)]
    t = time.perf_counter()
    r = N.rapprocher(rel, jr, CFG, AUJ, DEBUT)
    assert r["synthese"]["rapproches"] == n and time.perf_counter() - t < 10


def test_champs_des_releves_conserves_par_le_modele_pivot_et_deux_sources_identiques():
    from app.connectors.core import ENTITIES, normalize
    recs = releves_mt(MT940) + releves_mx(CAMT)
    for r in recs:
        assert set(r) <= set(ENTITIES["mouvement_releve"]), set(r) - set(ENTITIES["mouvement_releve"])
    pivot = [normalize("mouvement_releve", dict(r, fichier="f.fin"), None) for r in releves_mt(MT940)]
    jr = [ec("E1", date(2026, 12, 10), debit=5_000_000, lib="VIR8834120")]
    # deux opérations qui livrent le même relevé (simulation, ou MT940 et camt) : une seule fois
    rel = [dict(x, _source="sw:releves_mt") for x in pivot] + [dict(x, _source="sw:releves_mx") for x in pivot]
    r = N.rapprocher(rel, jr, CFG, date(2026, 12, 12), DEBUT)
    assert r["synthese"]["mouvements"] == 3 and r["synthese"]["rapproches"] == 1


def test_jours_ouvres_feries_et_ponts():
    from app.feries import Calendrier, jours_ouvres_entre
    cal = Calendrier("CI")
    # vendredi 24/12/2026 → lundi 28/12/2026 : 25 décembre férié, week-end : 1 seul jour ouvré (le 28)
    assert jours_ouvres_entre(date(2026, 12, 24), date(2026, 12, 28), cal) == 1
    assert jours_ouvres_entre(date(2026, 12, 24), date(2026, 12, 28)) == 2        # sans calendrier : lundi à vendredi
    vieux = _solde("solde_cloture", date(2026, 12, 24), 10, "R")
    r = N.rapprocher([vieux], [], CFG, date(2026, 12, 28), DEBUT, cal=cal)
    assert not any("retard" in a["texte"] for a in r["anomalies"])                 # pas de faux retard après Noël
    m = mvt(date(2026, 12, 23), 100, "debit", banque="Q")
    assert not N.rapprocher([m, vieux], [], CFG, date(2026, 12, 28), DEBUT, cal=cal)["anomalies"]   # 2 ouvrés : pas encore
    assert [a["regle"] for a in N.rapprocher([m, vieux], [], CFG, date(2026, 12, 29), DEBUT, cal=cal)["anomalies"]] == \
        ["nostro_suspens_releve"]                                                   # 3 jours ouvrés : signalé
    zero = N.valider_comptes([{**CFG, "suspens_jours": 0}])[0]
    assert N.rapprocher([mvt(AUJ, 5, "debit", banque="Z0")], [], zero, AUJ, DEBUT)["anomalies"][0]["regle"] == \
        "nostro_suspens_releve"                                                     # 0 : signalé le jour même
    # bornes de la 3.44 toujours admises (une configuration existante démarre)
    N.valider_comptes([{**CFG, "suspens_jours": 60, "retard_releve_jours": 30}])
    ControleComptable({"balance_delai_jours": 28})


def test_lots_reference_piece_et_virement_eclate():
    j = AUJ - timedelta(days=12)
    rel = [mvt(j, 3_000_000, "credit", "REM2026771"),                              # remise : 3 écritures
           mvt(j, 400_000, "debit", "SPLIT88123"), mvt(j, 600_000, "debit", "SPLIT88123"),   # virement éclaté
           mvt(j, 1_750_000, "debit", banque="PX")]                                 # pièce de 2 lignes, sans référence
    jr = [ec("A1", j, debit=1_000_000, lib="REM2026771 lot 1"), ec("A2", j, debit=1_500_000, lib="REM2026771 lot 2"),
          ec("A3", j + timedelta(days=1), debit=500_000, lib="REM2026771 lot 3"),
          ec("B1", j, credit=1_000_000, lib="Virement SPLIT88123"),
          dict(ec("C1", j, credit=1_000_000), piece="PIECE-77"), dict(ec("C2", j, credit=750_000), piece="PIECE-77")]
    r = N.rapprocher(rel, jr, CFG, AUJ, DEBUT)
    s = r["synthese"]
    assert s["par_lot"] == 3 and s["rapproches"] == 4 and s["ecritures_en_lot"] == 6 and s["mouvements_en_lot"] == 4
    assert not [a for a in r["anomalies"] if a["regle"] != "nostro_releve_incomplet"]
    # somme différente : pas de lot, rien n'est forcé
    r = N.rapprocher(rel[:1], jr[:2], CFG, AUJ, DEBUT)
    assert r["synthese"]["par_lot"] == 0 and r["synthese"]["suspens_releve"]["nombre"] == 1
    # une partie seulement des écritures du lot est proche : pas de lot partiel
    loin = [jr[0], jr[1], dict(jr[2], date=str(j + timedelta(days=9)))]
    assert N.rapprocher(rel[:1], loin, CFG, AUJ, DEBUT)["synthese"]["par_lot"] == 0


def test_preuve_de_solde_avec_un_lot_a_cheval_sur_la_fin_de_mois():
    fin = date(2026, 11, 30)
    rel = [_solde("solde_ouverture", fin, 0, "R30"), mvt(fin, 3_000, "credit", "REM5550012", releve="R30"),
           _solde("solde_cloture", fin, 3_000, "R30")]
    jr = [ec("A", fin, debit=2_000, lib="REM5550012"), ec("B", fin + timedelta(days=1), debit=1_000, lib="REM5550012")]
    bal = [{"compte": "1120", "solde_debiteur": 2_000, "solde_crediteur": 0}]
    p = N.rapprocher(rel, jr, CFG, AUJ, date(2026, 11, 10), bal, fin)["synthese"]["preuve"]
    # le lot n'est complet que le 1er décembre : à fin novembre, le mouvement et l'écriture A sont en suspens
    assert p["faite"] and p["ecart_non_explique"] == 0 and p["suspens_releve"] == 3_000 and p["suspens_livre"] == 2_000


def test_lot_par_piece_ne_casse_pas_les_appariements_un_pour_un():
    j = AUJ - timedelta(days=12)
    # 1. pièce de saisie groupée 400 000 + 600 000, et trois mouvements 400 000, 600 000 et 1 000 000
    rel = [mvt(j, 400_000, "debit", banque="A"), mvt(j, 600_000, "debit", banque="B"), mvt(j, 1_000_000, "debit", banque="C")]
    jr = [dict(ec("L1", j, credit=400_000), piece="BATCH-1"), dict(ec("L2", j, credit=600_000), piece="BATCH-1")]
    s = N.rapprocher(rel, jr, CFG, AUJ, DEBUT)["synthese"]
    assert s["par_montant_date"] == 2 and s["par_lot"] == 0 and s["suspens_releve"]["nombre"] == 1
    # 2. une écriture isolée de même montant que la pièce : concurrente, pas de lot ; l'isolée est rapprochée 1:1
    rel = [mvt(j, 1_000_000, "debit", banque="D")]
    jr = [dict(ec("P1", j, credit=600_000), piece="P1"), dict(ec("P2", j, credit=400_000), piece="P1"), ec("E", j, credit=1_000_000)]
    s = N.rapprocher(rel, jr, CFG, AUJ, DEBUT)["synthese"]
    assert s["par_lot"] == 0 and s["par_montant_date"] == 1 and s["suspens_livre"]["nombre"] == 2


def test_lot_par_piece_jamais_partiel_ni_de_net_nul():
    j = AUJ - timedelta(days=12)
    rel = [mvt(j, 500_000, "debit", "VIR5550123"), mvt(j, 500_000, "debit", banque="X")]
    jr = [dict(ec("L1", j, credit=500_000, lib="VIR5550123"), piece="PZ"), dict(ec("L2", j, credit=300_000), piece="PZ"),
          dict(ec("L3", j, credit=200_000), piece="PZ")]
    s = N.rapprocher(rel, jr, CFG, AUJ, DEBUT)["synthese"]
    assert s["par_reference"] == 1 and s["par_lot"] == 0                         # L1 prise : la pièce n'est plus entière
    rel = [mvt(j, 1_000_000, "debit", banque="Y")]
    jr = [dict(ec("C1", j, credit=600_000), piece="P2"), dict(ec("C2", j, credit=400_000), piece="P2"),
          dict(ec("C3", j, debit=1_000_000), piece="P2")]                       # contrepassation dans la pièce
    assert N.rapprocher(rel, jr, CFG, AUJ, DEBUT)["synthese"]["par_lot"] == 0


def test_lot_reference_avec_frais_de_sens_oppose():
    j = AUJ - timedelta(days=12)
    rel = [mvt(j, 3_000_000, "credit", "REM2026771"), mvt(j, 5_000, "debit", "REM2026771")]
    jr = [ec("A1", j, debit=2_000_000, lib="REM2026771"), ec("A2", j, debit=1_000_000, lib="REM2026771"),
          ec("F1", j, credit=5_000, lib="Frais REM2026771")]
    r = N.rapprocher(rel, jr, CFG, AUJ, DEBUT)
    s = r["synthese"]
    assert s["par_lot"] == 1 and s["rapproches"] == 2 and s["suspens_releve"]["nombre"] == 0 and s["suspens_livre"]["nombre"] == 0


def test_balance_m1_toujours_lue_avant_la_fin_du_mois():
    from app.feries import Calendrier, jours_ouvres_entre
    cal = Calendrier("CI")
    from app.controle_comptable import periode_balance
    # mai 2026 : 17 jours ouvrés en Côte d'Ivoire ; avec un délai de 20, avril est lu le dernier jour ouvré (29 mai)
    assert jours_ouvres_entre(date(2026, 4, 30), date(2026, 5, 31), cal) < 20
    assert periode_balance(date(2026, 5, 28), 20, cal) == "2026-03"
    assert periode_balance(date(2026, 5, 29), 20, cal) == "2026-04"
    # délai de 7 jours ouvrés : 2 janvier 2027 → novembre ; 12 janvier 2027 → décembre
    assert periode_balance(date(2027, 1, 4), 7, cal) == "2026-11" and periode_balance(date(2027, 1, 12), 7, cal) == "2026-12"
    assert periode_balance(date(2027, 1, 1), 0, cal) == "2026-12"


def test_lots_par_piece_rapides_sur_gros_volumes():
    import time
    j0 = AUJ - timedelta(days=20)
    n = 6000
    rel = [mvt(j0 + timedelta(days=k % 15), 2000 + 2 * k, "debit", banque=f"B{k}") for k in range(n)]
    jr = [dict(ec(f"E{k}{h}", j0 + timedelta(days=k % 15), credit=1000 + k), piece=f"P{k}") for k in range(n) for h in "ab"]
    t = time.perf_counter()
    s = N.rapprocher(rel, jr, CFG, AUJ, DEBUT)["synthese"]
    assert s["par_lot"] == n and time.perf_counter() - t < 10
