"""SOVRA Core — registre des systèmes d'IA et journal d'audit exportable.

La qualification de risque est INDICATIVE (référentiel : règlement européen sur l'IA, utile aussi comme
bonne pratique hors UE). Elle doit être validée par la conformité de la banque.
"""
import csv
import io

from . import agents, scoring, settings, tools

RISK = {
    "credit": ("haut risque potentiel",
               "Annexe III, point 5(b) : évaluation de la solvabilité de personnes physiques. Obligations "
               "applicables au 2 décembre 2027 (Digital Omnibus). L'assistant calcule et propose ; la décision "
               "reste humaine et motivée."),
    "fraude": ("hors haut risque (exception fraude)",
               "Annexe III, point 5(b) exclut les systèmes dont la finalité principale est la détection de fraude. "
               "À reconsidérer si le score est réutilisé pour l'octroi de crédit."),
    "default": ("risque limité",
                "Obligation de transparence (article 50) : les collaborateurs savent qu'ils échangent avec une IA."),
}
MESURES = ["Contrôle humain : actions engageantes soumises à validation quatre yeux",
           "Journalisation de chaque interaction, appel d'outil et décision",
           "Masquage des données personnelles avant le modèle de langage",
           "Réponses sourcées et vérification automatique (citations, chiffres)",
           "Hébergement sur site : aucune donnée transmise à un tiers"]


def registry(last_eval, custom=None):
    plan = settings.platform().get("plan", {})
    reg = tools.REGISTRY
    out = []
    for a in agents.available(["sovra-admin"], custom):
        caps = sorted({op["capacite"] for c in (reg.connectors.values() if reg else [])
                       if c.status() in ("pret", "simulation") for op in c.ops.values()}) \
            if "interroger_systeme" in a["tools"] else []
        level, why = RISK.get(a["id"], RISK["default"])
        out.append({"id": f"assistant-{a['id']}", "nom": a["name"],
                    "type": "IA générative (assistant à outils)" + (" — Studio" if a.get("personnalise") else ""),
                    "finalite": a["description"], "modele": plan.get("chat_model"), "outils": a["tools"],
                    "donnees": (["base documentaire CODEX"] if "rechercher_documents" in a["tools"] else []) + caps,
                    "classe_risque": level, "justification": why, "mesures": MESURES,
                    "evaluation": last_eval})
    finalites = {"fraude": ("Scoring de fraude AUGUR", "Détection d'opérations potentiellement frauduleuses "
                            "(surveillance et analyse)", ["opérations et transactions (connecteurs)"]),
                 "credit": ("Scoring crédit AUGUR", "Probabilité de défaut des demandes de crédit (aide à l'instruction)",
                            ["dossier de crédit (revenus, charges, apport, incidents, bureau de crédit)"])}
    for kind, (nom, finalite, donnees) in finalites.items():
        m = scoring.REGISTRY.models[kind]
        level, why = RISK[kind]
        eq = m.spec.get("equite")
        out.append({"id": f"augur-{kind}", "nom": nom, "type": "modèle prédictif explicable (régression logistique)",
                    "finalite": finalite, "modele": m.ident["source"], "outils": [], "donnees": donnees,
                    "classe_risque": level, "justification": why,
                    "mesures": ["Explication exacte de chaque score (contributions additives)",
                                "Mise en production d'une version par validation à quatre yeux, après contrôles "
                                "bloquants (performance, non-régression" + (", équité)" if kind == "credit" else ")"),
                                "Surveillance de dérive (PSI)", *MESURES[:2]],
                    "evaluation": {"auc": m.spec["metriques"]["auc"], "gini": m.spec["metriques"]["gini"],
                                   "ratio_impact": eq.get("ratio_impact") if eq else None,
                                   "donnees": (m.spec.get("entrainement") or {}).get("donnees")}})
    return out


# ── Documentation technique générée (structure de l'annexe IV du règlement sur l'IA) ────────────────────────
def _md_table(head, rows):
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *["| " + " | ".join(str(c) for c in r) + " |" for r in rows]]


def documentation(s, ctx):
    """Projet de documentation technique d'un système d'IA, alimenté par les données RÉELLES de la plateforme.
    Les éléments qui relèvent de la banque (organisation, normes, déclaration) sont marqués « À compléter »."""
    integ, m = ctx.get("integrite") or {}, ctx.get("modele") or {}
    L = [f"# Documentation technique — {s['nom']}", "",
         f"> Projet généré automatiquement par SOVRA le {ctx['genere_le'][:16].replace('T', ' ')} UTC à partir de l'état réel "
         "de la plateforme. À relire, compléter et valider par la fonction conformité avant tout usage réglementaire.", "",
         "## 1. Description générale", "",
         *_md_table(["Élément", "Valeur"], [
             ["Identifiant", f"`{s['id']}`"], ["Type", s["type"]], ["Finalité prévue", s["finalite"]],
             ["Déployeur", ctx.get("banque", "À compléter")], ["Version de la plateforme", f"SOVRA {settings.VERSION}"],
             ["Modèle", s.get("modele") or "—"], ["Classification (indicative)", f"**{s['classe_risque']}**"]]),
         "", f"**Justification** : {s['justification']}", "",
         "## 2. Éléments du système et processus de développement", ""]
    if s.get("outils"):
        L += ["**Outils à disposition de l'agent** : " + ", ".join(f"`{t}`" for t in s["outils"]) + ".", ""]
    if s.get("donnees"):
        L += ["**Sources de données** : " + " ; ".join(s["donnees"]) + ". Accès aux systèmes en lecture seule.", ""]
    if ctx.get("studio"):
        st = ctx["studio"]
        L += [f"**Conception (Studio)** : version publiée v{st['publiee']['version']}, empreinte `{st['publiee']['empreinte']}`, "
              f"publiée par {st['publiee']['par']} et validée par {st['publiee']['valide_par']}. Les consignes de la version "
              "publiée sont jointes en annexe A.", ""]
    if m:
        t = m.get("entrainement") or {}
        L += [f"**Modèle** : {t.get('algorithme')}, variables v{m.get('version_variables')}, entraîné le {str(t.get('date'))[:10]} "
              f"sur : {t.get('donnees')} ({t.get('lignes')} lignes). Validation : {t.get('validation', '—')}.", ""]
        if (m.get("qualite_donnees") or {}).get("alertes"):
            L += ["**Qualité des données d'entraînement (alertes)** :", *[f"- {a}" for a in m["qualite_donnees"]["alertes"]], ""]
    L += ["## 3. Fonctionnement, contrôle humain et journalisation", "",
          "**Mesures en place** :", *[f"- {x}" for x in s["mesures"]], ""]
    mat = ctx.get("matrice") or {}
    if mat:
        rows = []
        for kind, paliers in mat["regles"].items():
            for p in paliers:
                rows.append([kind, f"≤ {p['jusqua']:,.0f} {mat['devise']}".replace(",", " ") if p.get("jusqua") else "au-delà / tout montant",
                             " puis ".join(" ou ".join(sig) for sig in p["signatures"])])
        L += ["**Contrôle humain (article 14)** : aucune action engageante n'est exécutée par l'IA ; toute proposition suit "
              "la matrice de délégation (signatures successives, délais, escalade sans décision automatique) :", "",
              *_md_table(["Type de demande", "Palier", "Signatures requises"], rows), ""]
    L += ["**Journalisation (article 12)** : chaque interaction, appel de connecteur, alerte, décision, clôture de dossier "
          "et changement de configuration est inscrit dans un journal chaîné (SHA-256) et scellé (signature Ed25519, "
          "clé hors base, copie externe des sceaux). Le journal ne contient que des métadonnées et des empreintes.", ""]
    if integ:
        L += ["**Attestation d'intégrité du journal** (vérification du " + str(integ.get("verifie_le", ""))[:16].replace("T", " ") + " UTC) :", "",
              *_md_table(["Contrôle", "Résultat"], [
                  ["Intégrité", "✅ intègre" if integ.get("integre") else f"❌ {len(integ.get('anomalies', []))} anomalie(s)"],
                  ["Entrées vérifiées", integ.get("entrees")],
                  ["Tête de chaîne", f"n° {(integ.get('tete') or {}).get('seq')} — `{(integ.get('tete') or {}).get('hash', '')[:32]}…`"],
                  ["Dernier sceau valide", f"n° {integ.get('dernier_sceau_valide')} ; {integ.get('non_scellees')} entrée(s) non encore scellée(s)"],
                  ["Clés de confiance", ", ".join(f"`{k}`" for k in integ.get("cles_de_confiance", []))],
                  ["Décisions / clôtures contrôlées", f"{integ.get('decisions_controlees')} / {integ.get('dossiers_controles')}"]]), ""]
    L += ["## 4. Performances et exactitude (article 15)", ""]
    ev = s.get("evaluation") or {}
    if m:
        mt = m["metriques"]
        L += _md_table(["AUC", "Gini", "KS", "Brier", "Taux d'événement"],
                       [[mt["auc"], mt["gini"], mt["ks"], mt["brier"], f"{mt['taux_evenement']:.2%}"]]) + [""]
        if m.get("equite"):
            L += [f"**Équité** : ratio d'impact {m['equite']['ratio_impact']} ({m['equite']['regle']}).", ""]
        if ctx.get("derive"):
            d = ctx["derive"]
            L += [f"**Dérive en production** : {d['etat']}" + (f" (PSI {d['psi']}, {d['observations']} scores)" if d.get("psi") is not None else ""), ""]
    elif ev:
        L += [f"**Dernière évaluation de la plateforme** : score {ev.get('score')} ({str(ev.get('date', ''))[:10]}).", ""]
    if ctx.get("studio") and ctx["studio"].get("essai_publie"):
        e = ctx["studio"]["essai_publie"]
        L += [f"**Tests avant publication (Studio)** : score {e['score']}, garde-fous {'réussis' if e['garde_fous_ok'] else 'en échec'}, "
              f"{len(e['resultats'])} cas joués le {e['le'][:10]}.", ""]
    if not (m or ev or ctx.get("studio")):
        L += ["À compléter : aucune évaluation enregistrée.", ""]
    L += ["## 5. Gestion des risques", "",
          f"- Classification indicative : {s['classe_risque']}.",
          "- Risques résiduels et mesures complémentaires : **À compléter** par la fonction risques.", "",
          "## 6. Modifications au cours du cycle de vie", ""]
    ch = ctx.get("changements") or []
    L += (_md_table(["Date (UTC)", "Événement", "Acteur", "Maillon du journal"],
                    [[c["ts"][:16].replace("T", " "), c["type"], c["acteur"] or "—", f"n° {c['seq']}"] for c in ch[-40:]])
          if ch else ["Aucune modification journalisée."]) + [""]
    L += ["## 7. Normes harmonisées et spécifications appliquées", "", "**À compléter** par la banque.", "",
          "## 8. Déclaration UE de conformité", "", "**À compléter** (le cas échéant, pour les systèmes à haut risque).", "",
          "## 9. Surveillance après la mise en service", "",
          "- Évaluation continue de la qualité des réponses (banc d'évaluation, retours des utilisateurs).",
          "- Vérification horaire de l'intégrité du journal, alerte en cas d'anomalie.",
          "- Pour les modèles AUGUR : surveillance de la dérive (PSI) et réentraînement soumis aux quatre yeux.", ""]
    if ctx.get("studio"):
        L += ["## Annexe A — Consignes de la version publiée", "", "```", ctx["studio"]["publiee"]["spec"]["prompt"], "```", ""]
    return "\n".join(L)


EXPORTS = {
    "interactions": ["created_at", "id", "user_id", "assistant", "question", "latency_ms", "sources", "tools", "status"],
    "decisions": ["created_at", "id", "kind", "title", "risk", "montant_ref", "regle", "echeance", "niveau_escalade",
                  "status", "requested_by", "assistant", "signatures", "decided_by", "decided_at", "comment"],
    "connecteurs": ["created_at", "connecteur", "operation", "utilisateur", "duree_ms", "lignes", "erreur"],
    "alertes": ["created_at", "id", "source", "reference", "score", "niveau", "motifs", "statut", "action_id"],
}


def _neutre(v):
    """Injection de formule (CSV ouvert dans un tableur) : un texte qui commence par = + - @ tabulation ou retour
    chariot est préfixé d'une apostrophe, il reste du texte. Les nombres ne sont pas touchés."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


def _cell(k, v):
    if k == "signatures" and isinstance(v, list):  # « rôles → signataire (décision, date) » pour chaque signature
        return _neutre(" | ".join(f"{' ou '.join(s.get('roles', []))} → {s.get('par') or 'en attente'}"
                                  + (f" ({s.get('decision')}, {str(s.get('le'))[:16]})" if s.get("par") else "")
                                  for s in v))
    if isinstance(v, list):
        return _neutre(", ".join(str(x) for x in v))
    return _neutre(v)


def to_csv(kind, rows):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=EXPORTS[kind], extrasaction="ignore", delimiter=";")
    w.writeheader()
    for r in rows:
        w.writerow({k: _cell(k, v) for k, v in r.items()})
    return "﻿" + buf.getvalue()  # BOM : ouverture directe dans Excel
