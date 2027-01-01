"""SOVRA Core — packs réglementaires (UMOA, CEMAC…) : un ensemble cohérent, versionné, installé à quatre yeux.

Un pack (app/packs/<id>.yaml) apporte :
  • des FICHES par domaine (obligations résumées, références avec leur statut, apport de SOVRA, points de
    vigilance), versées dans la base de connaissance (espace « reglementaire ») par le chemin normal : contrôle
    d'injection, versions — une mise à jour crée une nouvelle version des seules fiches modifiées ;
  • une fiche des TRANSPOSITIONS NATIONALES (textes communautaires à transposer : loi par pays, avec statut) ;
  • des MODÈLES DE MISSION et des ASSISTANTS installés comme BROUILLONS du Studio : rien n'est mis en service
    sans essai (ou tests) puis publication à quatre yeux ;
  • un CALENDRIER d'obligations périodiques (rappels, preuve de réalisation) ;
  • des paramètres prudentiels sourcés, chacun avec son statut (la banque complète ou ajuste dans son profil).
L'installation est une décision à quatre yeux (« installation_pack »).

Du résumé à la référence de la banque — VALIDATION RÉGLEMENTAIRE (« validation_reglementaire », quatre yeux) :
  • une RÉFÉRENCE est confirmée (en vigueur / abrogée) par la conformité sur PIÈCE : le texte officiel, versé
    dans l'espace réglementaire, est joint (empreinte SHA-256) ; une transposition nationale « à identifier »
    reçoit son intitulé exact. Le statut validé par la banque prime sur celui du pack ;
  • une FICHE est relue et validée : la validation porte sur son contenu exact (empreinte) et devient
    « à renouveler » si une mise à jour du pack la modifie.
Les fiches versées dans la base portent ces validations : l'assistant cite une synthèse VALIDÉE PAR LA BANQUE et le
texte officiel joint, et non plus un simple résumé de SOVRA.
"""
import hashlib
from pathlib import Path

import yaml

from . import agents, audit, auth, obligations
from .feries import PAYS
from .modeles_mission import ModeleError, normalize, validate
from .store import new_id

DIR = Path(__file__).parent / "packs"


def dirs():
    """Packs livrés avec SOVRA, puis packs de la BANQUE (zones hors UMOA/CEMAC, créés avec « sovra pack modele »)."""
    from . import settings
    extra = Path(settings.PACKS_BANQUE_DIR) if settings.PACKS_BANQUE_DIR else None
    return [DIR] + ([extra] if extra and extra.is_dir() else [])
KIND, KIND_VAL = "pack", "validation_reglementaire"
STATUTS = {"en_vigueur": "en vigueur", "a_confirmer": "à confirmer", "abroge": "abrogé"}
UNITES = ("ratio", "multiple", "montant")
FICHES_SPECIALES = ("references", "transpositions")


def load(pid):
    if not pid.replace("-", "").isalnum():
        raise ValueError("Pack inconnu")
    for d in dirs():
        if (f := d / f"{pid}.yaml").exists():
            p = yaml.safe_load(f.read_text())
            # mention imposée sur tout contenu réglementaire affiché, y compris un pack fourni par la banque
            av = str(p.get("avertissement") or "").strip()
            if "avis juridique" not in av.lower():
                p["avertissement"] = (av + " " if av else "") + AVIS
            return p
    raise ValueError("Pack inconnu")


AVIS = ("Fiches de synthèse paraphrasées, à vérifier sur les textes officiels : ce n'est pas un avis juridique "
        "et cela ne remplace pas la fonction conformité.")


def available():
    return sorted({f.stem for d in dirs() for f in d.glob("*.yaml")})


def universel(p):
    return p.get("portee") == "universelle"


def pays_du_pack(p):
    """Pays couverts : table des zones SOVRA (UMOA, CEMAC), ou liste « pays » d'un pack de la banque."""
    return set(p.get("pays") or [c for c, (_, z) in PAYS.items() if z == p["id"]])


def h(md):
    return hashlib.sha256(md.encode()).hexdigest()[:16]


def check(p):
    """Contrôles bloquants du contenu (exécutés aussi par les tests) → liste d'erreurs."""
    err = []
    codes = {r["code"] for r in p.get("references") or []}
    for r in p.get("references") or []:
        if r.get("statut") not in STATUTS:
            err.append(f"référence {r.get('code')} : statut inconnu")
        if r.get("remplace_par") and r["remplace_par"] not in codes:
            err.append(f"référence {r['code']} : remplace_par inconnu ({r['remplace_par']})")
        if r.get("pays") or r.get("transpose"):
            if r.get("pays") not in pays_du_pack(p):
                err.append(f"référence {r['code']} : pays hors zone ({r.get('pays')})")
            if r.get("transpose") not in codes:
                err.append(f"référence {r['code']} : texte transposé inconnu ({r.get('transpose')})")
    for d in p.get("domaines") or []:
        if d["id"] in FICHES_SPECIALES:
            err.append(f"domaine {d['id']} : identifiant réservé")
        if unknown := set(d.get("references") or []) - codes:
            err.append(f"domaine {d['id']} : références inconnues {sorted(unknown)}")
    for m in p.get("missions") or []:
        err += [f"mission {m['id']} : {e}" for e in validate(normalize(m))]
    for a in p.get("assistants") or []:
        try:
            agents.validate_custom({**a, "id": a["id"]}, auth.ALL_ROLES)
        except ValueError as e:
            err.append(f"assistant {a['id']} : {e}")
    for o in p.get("obligations") or []:
        if unknown := set(o.get("references") or []) - codes:
            err.append(f"obligation {o['id']} : références inconnues {sorted(unknown)}")
        if o.get("periodicite") not in obligations.PERIODICITES:
            err.append(f"obligation {o['id']} : périodicité inconnue")
        else:
            try:
                if obligations.valider_regle(o["periodicite"], o.get("regle") or {}) != (o.get("regle") or {}):
                    err.append(f"obligation {o['id']} : règle d'échéance non normalisée")
            except ValueError as e:
                err.append(f"obligation {o['id']} : {e}")
        if o.get("preparation_jours") is not None and (isinstance(o["preparation_jours"], bool)
                                                      or not isinstance(o["preparation_jours"], int)
                                                      or not 0 <= o["preparation_jours"] <= 120):
            err.append(f"obligation {o['id']} : preparation_jours entre 0 et 120")
    for k, v in (p.get("parametres_prudentiels") or {}).items():
        if not isinstance(v, dict) or not v.get("libelle") or v.get("unite") not in UNITES or v.get("statut") not in STATUTS:
            err.append(f"paramètre {k} : libellé, unité ({'/'.join(UNITES)}) et statut requis")
        elif v.get("valeur") is None and v["statut"] != "a_confirmer":
            err.append(f"paramètre {k} : sans valeur, il doit être « à confirmer »")
        elif v.get("valeur") is not None and not v.get("source"):
            err.append(f"paramètre {k} : une valeur doit être sourcée")
    return err


# ── Statuts effectifs : pack + validations de la conformité + profil de la banque ──────────────────────────────
def effective(p, vals=None, profil=None):
    """Copie du pack où les validations de la banque priment (statut, intitulé exact, texte officiel joint) et où
    les paramètres saisis dans le profil remplacent ceux du pack."""
    vals = vals or {}
    out = {**p, "references": []}
    for r in p.get("references") or []:
        v = vals.get(r["code"])
        r = dict(r, statut_pack=r["statut"])
        if v and _validation_perimee(r, v):
            # le pack a changé le statut depuis la confirmation : elle ne masque pas le nouveau statut, à renouveler
            r["validation_perimee"] = v
        elif v:
            r.update(statut=v["statut"], validation=v, **({"titre": v["titre_local"]} if v.get("titre_local") else {}))
        out["references"].append(r)
    pp = {}
    loc = (profil or {}).get("parametres") or {}
    for k, v in (p.get("parametres_prudentiels") or {}).items():
        pp[k] = dict(v, valeur_pack=v.get("valeur"))
        if k in loc and loc[k] is not None:
            pp[k].update(valeur=loc[k], saisi_par_banque=True)
    out["parametres_prudentiels"] = pp
    return out


def _validation_perimee(r, v):
    """Une confirmation ne vaut que pour le statut du pack sous lequel elle a été donnée. Les confirmations antérieures
    à la 3.70 ne mémorisent pas ce statut : pour une référence que le pack a expressément remise « à revalider »
    (revalider: true), elles sont tenues pour antérieures au changement."""
    if v.get("statut_pack") is not None:
        return v["statut_pack"] != r["statut"]
    return bool(r.get("revalider"))


def _ref_line(r, refs):
    s = f"- **{r['titre']}**" + (f" ({r['date']})" if r.get("date") else "") + f" — {r['autorite']} — statut : " \
        f"**{STATUTS[r['statut']]}**"
    v = r.get("validation")
    if v:
        s += f" (confirmé par la conformité de l'établissement le {str(v['le'])[:10]}"
        s += f", texte officiel joint : « {v['document']['titre']} »)" if v.get("document") else ")"
    elif r.get("validation_perimee"):
        s += (f" (une confirmation de la conformité du {str(r['validation_perimee'].get('le', ''))[:10]} précède la mise à "
              "jour du pack qui a changé ce statut : à renouveler)")
    if r.get("note"):
        s += f". {r['note']}"
    if r.get("remplace_par"):
        s += f" Remplacé par {refs[r['remplace_par']]['titre']}."
    return s


def _validation_footer(fv, contenu):
    if not fv:
        return ""
    if fv.get("empreinte") != h(contenu):
        return ("\n## Validation par la conformité\n\nUne validation antérieure existe, mais la fiche a changé depuis "
                "(mise à jour du pack) : relecture à renouveler.\n")
    return (f"\n## Validation par la conformité\n\nFiche relue et validée par la conformité de l'établissement le "
            f"{str(fv['le'])[:10]} (demande de {fv.get('demande_par')}, validation de {fv.get('valide_par')}). "
            f"Points vérifiés : {fv.get('commentaire', '')}\n")


def fiche(p, d, vals=None, profil=None):
    """Fiche Markdown d'un domaine : ce qui est versé dans la base de connaissance."""
    e = effective(p, vals, profil)
    refs = {r["code"]: r for r in e["references"]}
    # Pas de numéro de version ni de date de veille ici : une fiche ne change (nouvelle version dans la base)
    # que si son CONTENU change. La version installée est tracée dans l'installation et dans la fiche d'index.
    L = [f"# {p['nom']} — {d['titre']}", "", f"> {p['avertissement']}", "",
         "## Obligations principales", "", *[f"- {o}" for o in d.get("obligations") or []], "",
         "## Textes de référence", ""]
    L += [_ref_line(refs[c], refs) for c in d.get("references") or []]
    if d.get("vigilance"):
        L += ["", "## Points de vigilance", "", *[f"- {v}" for v in d["vigilance"]]]
    if d.get("apport_sovra"):
        L += ["", "## Ce que SOVRA apporte", "", *[f"- {v}" for v in d["apport_sovra"]]]
    return "\n".join(L) + "\n"


def transpositions(p, vals=None, profil=None):
    """Fiche des transpositions nationales, pays de l'établissement en tête."""
    e = effective(p, vals, profil)
    refs = {r["code"]: r for r in e["references"]}
    tr = [r for r in e["references"] if r.get("pays")]
    if not tr:
        return None
    mine = (profil or {}).get("pays") or []
    L = [f"# {p['nom']} — transpositions nationales", "", f"> {p['avertissement']}", "",
         p.get("transposition_note", ""), ""]
    for c in sorted({r["pays"] for r in tr}, key=lambda c: (c not in mine, mine.index(c) if c in mine else 0, c)):
        L += [f"## {PAYS.get(c, (c,))[0]}" + (" (pays de l'établissement)" if c in mine else ""), ""]
        for r in [x for x in tr if x["pays"] == c]:
            L.append(f"- Transposition de : {refs[r['transpose']]['titre']}")
            L.append("  " + _ref_line(r, refs)[2:])
        L.append("")
    return "\n".join(L) + "\n"


def index(p, vals=None, profil=None):
    """Fiche d'ensemble : toutes les références et leur statut (y compris les textes abrogés et leur remplaçant)."""
    e = effective(p, vals, profil)
    refs = {r["code"]: r for r in e["references"]}
    L = [f"# {p['nom']} — textes de référence", "", f"> Veille au {p['veille_le']} (pack {p['id']} v{p['version']}). "
         f"{p['avertissement']}", "", f"Zone : {p['zone']}. Autorités : {', '.join(p['autorites'])}.", ""]
    L += [_ref_line(r, refs) for r in e["references"] if not r.get("pays")]
    pp = e.get("parametres_prudentiels") or {}
    if pp:
        L += ["", "## Paramètres prudentiels", ""]
        for v in pp.values():
            val = v.get("valeur")
            txt = "à renseigner par la direction des risques" if val is None else (
                f"{val * 100:g} %" if v["unite"] == "ratio" else f"{val:g} fois les fonds propres" if v["unite"] == "multiple"
                else f"{val:,.0f} {p['devise']}".replace(",", " "))
            L.append(f"- {v['libelle']} : {txt}" + (" (saisi par l'établissement)" if v.get("saisi_par_banque") else "")
                     + f" — statut : {STATUTS[v['statut']]}" + (f" — source : {v['source']}" if v.get("source") else ""))
    return "\n".join(L) + "\n"


def documents(p, vals=None, profil=None, fvals=None):
    """Toutes les fiches du pack (nom de fichier, titre, Markdown), validations de fiche comprises."""
    fvals = fvals or {}
    out = [("references", f"{p['nom']} — textes de référence", index(p, vals, profil))]
    if t := transpositions(p, vals, profil):
        out.append(("transpositions", f"{p['nom']} — transpositions nationales", t))
    out += [(d["id"], f"{p['nom']} — {d['titre']}", fiche(p, d, vals, profil)) for d in p.get("domaines") or []]
    raw = contenu_brut(p)
    return [(f"pack-{p['id']}-{i}.md", t, md + _validation_footer(fvals.get(i), raw.get(i, md))) for i, t, md in out]


def contenu_brut(p):
    """Contenu de chaque fiche tel que fourni par le PACK (sans validations locales) : base de l'empreinte d'une
    validation de fiche, qui reste ainsi valable quand la banque confirme une référence, et tombe si le pack change."""
    out = {"references": index(p), **{d["id"]: fiche(p, d) for d in p.get("domaines") or []}}
    if t := transpositions(p):
        out["transpositions"] = t
    return out


class Packs:
    def __init__(self, store, codex, studio, modeles, profil=None):
        self.store, self.codex, self.studio, self.modeles = store, codex, studio, modeles
        self.profil = profil  # objet Profil (profil réglementaire de l'établissement), facultatif

    async def _profil(self, pid=None):
        """Profil qui personnalise un pack. Groupe : profil de la première filiale de la zone du pack (siège
        d'abord), avec TOUS les pays des filiales de cette zone (transpositions nationales de chacune)."""
        from . import groupe
        if not self.profil:
            return {}
        if groupe.actif() and pid:
            fl = [f for f in groupe.perimetre({"service": True}) if groupe.zone(f) == pid]
            if fl:
                p = dict(await self.profil.get(fl[0]))
                p["zone"] = pid
                p["pays"] = list(dict.fromkeys((p.get("pays") or []) + [groupe.filiales()[f]["pays"] for f in fl]))
                return p
        return await self.profil.get()

    @staticmethod
    def espace(pid):
        """Fiches d'un pack : espace du RÉGULATEUR (commun aux filiales de la zone) dans un groupe ; socle universel
        (GAFI) : niveau GROUPE, commun à toutes les filiales."""
        from . import groupe
        if groupe.actif() and universel(load(pid)):
            return "groupe/reglementaire"
        return f"{pid}/reglementaire" if groupe.actif() and pid in groupe.zones() else "reglementaire"

    async def validations(self, pid):
        refs, fiches = {}, {}
        for v in await self.store.list_objects(KIND_VAL, 2000):
            if not v["id"].startswith(f"{pid}:") or not v.get("valide_par"):
                continue
            cible, ident = v.get("cible"), v.get("ident")
            (refs if cible == "reference" else fiches)[ident] = v
        return refs, fiches

    async def pending(self, pid):
        return {v["ident"]: v["demande_id"] for v in await self.store.list_objects(KIND_VAL, 2000)
                if v["id"].startswith(f"{pid}:") and v.get("demande_id")}

    def _mine(self, r, prof):
        return not r.get("pays") or r["pays"] in ((prof or {}).get("pays") or [])

    async def list(self):
        out = []
        for pid in available():
            prof = await self._profil(pid)
            p = load(pid)
            vals, _ = await self.validations(pid)
            e = effective(p, vals, prof)
            inst = await self.store.get_object(KIND, pid) or {}
            ac = [r for r in e["references"] if r["statut"] == "a_confirmer"]
            out.append({"id": pid, "nom": p["nom"], "zone": p["zone"], "version": p["version"], "veille_le": p["veille_le"],
                        "installe": inst.get("version"), "statut": inst.get("statut", "non_installe"),
                        "demande_id": inst.get("demande_id"), "references": len(p["references"]),
                        "a_confirmer": len(ac), "a_confirmer_vous": sum(self._mine(r, prof) for r in ac)
                        if prof.get("zone") == pid else None, "confirmees": len(vals), "universel": universel(p),
                        "missions": len(p.get("missions") or []), "assistants": len(p.get("assistants") or []),
                        "obligations": len(p.get("obligations") or [])})
        return out

    async def view(self, pid):
        p = load(pid)
        inst = await self.store.get_object(KIND, pid) or {}
        prof = await self._profil(pid)
        vals, fvals = await self.validations(pid)
        e = effective(p, vals, prof)
        raw = contenu_brut(p)
        fiches = [{"domaine": i, "titre": t, "validation": fvals.get(i),
                   "validation_a_jour": bool(fvals.get(i)) and fvals[i].get("empreinte") == h(raw[i])}
                  for i, t in [("references", "Textes de référence")] + ([("transpositions", "Transpositions nationales")]
                                                                          if "transpositions" in raw else [])
                  + [(d["id"], d["titre"]) for d in p.get("domaines") or []]]
        return {**e, "installation": inst, "erreurs": check(p), "fiches": fiches, "en_attente": await self.pending(pid),
                "profil": {"zone": prof.get("zone"), "pays": prof.get("pays") or []}}

    async def fiche_md(self, pid, ident):
        p = load(pid)
        vals, fvals = await self.validations(pid)
        doc = next((d for d in documents(p, vals, await self._profil(pid), fvals) if d[0] == f"pack-{pid}-{ident}.md"), None)
        if not doc:
            raise ValueError("Fiche inconnue")
        return doc[2]

    # ── Installation ─────────────────────────────────────────────────────────────────────────────────────────
    async def request_install(self, pid, motif, user):
        from . import groupe
        p = load(pid)
        if groupe.actif() and universel(p) and set(groupe.filiales()) - set(groupe.perimetre(user, avec_distantes=True)):
            raise ValueError(f"Socle {pid.upper()} : il sert toutes les filiales du groupe ; installation par les fonctions du groupe")
        elif groupe.actif() and not universel(p) and not groupe.couvre_zone(user, pid):
            raise ValueError(f"Pack {pid.upper()} : il sert toutes les filiales de la zone ; votre périmètre doit les couvrir")
        if err := check(p):
            raise ValueError("Pack invalide : " + " ; ".join(err[:3]))
        inst = await self.store.get_object(KIND, pid) or {}
        if inst.get("statut") == "en_validation":
            raise ValueError("Une demande d'installation est déjà en attente")
        if inst.get("version") == p["version"] and inst.get("statut") == "installe":
            raise ValueError("Cette version du pack est déjà installée")
        nb = sum(r["statut"] == "a_confirmer" for r in p["references"])
        a = await self.store.create_approval({
            "id": new_id("act_"), "kind": "installation_pack", "risk": "modere",
            "title": f"Installation du {p['nom']} v{p['version']}" + (f" (mise à jour de v{inst['version']})"
                                                                    if inst.get("version") else ""),
            "summary": f"Veille au {p['veille_le']}. {len(p.get('domaines') or [])} fiches versées dans l'espace "
                       f"réglementaire, {len(p['references'])} références dont {nb} « à confirmer » ; "
                       f"{len(p.get('missions') or [])} modèles de mission et {len(p.get('assistants') or [])} "
                       f"assistant(s) installés comme BROUILLONS (essai et validation exigés avant usage) ; "
                       f"{len(p.get('obligations') or [])} obligations au calendrier. La matrice de délégation se règle "
                       "dans le profil réglementaire (validation distincte)."
                       + (f" Motif : {motif.strip()}" if (motif or "").strip() else ""),
            "payload": {"pack": pid, "version": p["version"], "empreinte": hashlib.sha256(
                (DIR / f"{pid}.yaml").read_bytes()).hexdigest()[:16]},
            "requested_by": user.get("name"), "assistant": "packs"})
        await self.store.put_object(KIND, pid, {**{k: v for k, v in inst.items() if k not in (
            "id", "owner", "created_at", "updated_at")}, "statut": "en_validation", "demande_id": a["id"]})
        await audit.record("pack.demande_installation", user.get("name"), pid, version=p["version"])
        return a

    async def on_decision(self, approval):
        pl = approval.get("payload") or {}
        pid = pl.get("pack")
        inst = await self.store.get_object(KIND, pid) or {}
        if inst.get("demande_id") != approval["id"]:
            return
        keep = {k: v for k, v in inst.items() if k not in ("id", "owner", "created_at", "updated_at")}
        if approval["status"] != "approuvee":
            keep.update(statut="installe" if inst.get("version") else "non_installe", demande_id=None)
            await self.store.put_object(KIND, pid, keep)
            return await audit.record("pack.installation_refusee", approval.get("decided_by"), pid)
        cur = hashlib.sha256((DIR / f"{pid}.yaml").read_bytes()).hexdigest()[:16]
        if cur != pl.get("empreinte"):  # le fichier du pack a changé depuis la demande : on n'installe pas autre chose
            keep.update(statut="installe" if inst.get("version") else "non_installe", demande_id=None)
            await self.store.put_object(KIND, pid, keep)
            return await audit.record("pack.installation_annulee", "SOVRA", pid, motif="pack modifié depuis la demande")
        user = self._user(pid, approval)
        rapport = await self.install(pid, user)
        await self.store.put_object(KIND, pid, {**keep, "statut": "installe", "demande_id": None,
                                                "version": pl["version"], "installe_le": audit.now(),
                                                "demande_par": approval.get("requested_by"),
                                                "valide_par": approval.get("decided_by"), "rapport": rapport})
        await audit.record("pack.installation", approval.get("decided_by"), pid, version=pl["version"],
                           fiches=len(rapport["fiches"]), brouillons=len(rapport["missions"]) + len(rapport["assistants"]))

    def _user(self, pid, approval):
        return {"sub": "sovra-packs", "name": f"Pack {pid} (demandé par {approval.get('requested_by')}, validé par "
                                              f"{approval.get('decided_by')})", "roles": auth.ALL_ROLES}

    async def ingest_fiches(self, pid, user):
        p = load(pid)
        vals, fvals = await self.validations(pid)
        out = []
        for nom, titre, md in documents(p, vals, await self._profil(pid), fvals):
            jid = new_id("job_")
            await self.store.create_job({"id": jid, "filename": nom, "collection": "connaissance", "espace": self.espace(pid),
                                         "status": "en_file", "progress": 0, "message": "En file d'attente",
                                         "created_by": user["sub"]})
            await self.codex.ingest(jid, nom, md.encode(), "text/markdown", "connaissance", self.espace(pid), titre,
                                    user["sub"])
            job = next((j for j in await self.store.list_jobs() if j["id"] == jid), {})
            msg = job.get("message") or ""
            out.append({"titre": titre, "resultat": "inchangee" if "identique" in msg.lower()
                        or "déjà" in msg.lower() else job.get("status"), "message": msg[:200]})
        return out

    async def refresh(self, pid, user):
        """Re-verse les fiches d'un pack INSTALLÉ (après une validation ou un changement de profil) : seules les
        fiches dont le contenu change reçoivent une nouvelle version."""
        inst = await self.store.get_object(KIND, pid) or {}
        if inst.get("version"):
            return await self.ingest_fiches(pid, user)
        return []

    async def install(self, pid, user):
        p = load(pid)
        rep = {"fiches": await self.ingest_fiches(pid, user), "missions": [], "assistants": [], "obligations": []}
        for m in p.get("missions") or []:
            mid = f"{m['id']}"
            try:
                if not await self.store.get_object("modele_mission", mid):
                    await self.modeles.create(mid, None, user)
                await self.modeles.save_draft(mid, m, user)
                o = await self.modeles.get(mid)
                o["origine"] = f"pack {pid} v{p['version']}"
                await self.modeles._save(o, user["name"], "pack", f"brouillon fourni par le pack {pid} v{p['version']}")
                rep["missions"].append({"id": mid, "resultat": "brouillon"})
            except ModeleError as e:
                rep["missions"].append({"id": mid, "resultat": "non_modifie", "motif": str(e.message)})
        for a in p.get("assistants") or []:
            spec = {k: a[k] for k in ("name", "description", "prompt", "tools", "roles", "suggestions", "icon", "color",
                                      "collection") if k in a}
            try:
                await self.studio.save_draft(a["id"], spec, user)
                if a.get("cas"):
                    await self.studio.set_cases(a["id"], a["cas"], user)
                rep["assistants"].append({"id": a["id"], "resultat": "brouillon"})
            except Exception as e:  # ex. publication en cours de validation : le brouillon n'est pas touché
                rep["assistants"].append({"id": a["id"], "resultat": "non_modifie", "motif": str(getattr(e, "message", e))})
        for o in p.get("obligations") or []:
            rep["obligations"].append(await obligations.install(self.store, pid, o, p["version"]))
        return rep

    # ── Validation réglementaire (quatre yeux) ───────────────────────────────────────────────────────────────
    async def request_validation(self, pid, body, user):
        p = load(pid)
        cible, ident = body.get("cible"), body.get("ident")
        com = (body.get("commentaire") or "").strip()
        refs = {r["code"]: r for r in p["references"]}
        doc = None
        if body.get("document_id"):
            d = next((x for x in await self.store.list_documents() if x["id"] == body["document_id"]), None)
            if not d or d.get("espace") not in ("reglementaire", self.espace(pid)) or d.get("status") != "pret":
                raise ValueError("Le texte officiel doit être un document prêt de l'espace réglementaire")
            if str(d.get("source") or d.get("filename") or "").startswith("pack-"):
                raise ValueError("Une fiche de synthèse ne peut pas servir de texte officiel")
            doc = {"id": d["id"], "titre": d.get("titre") or d.get("filename"), "sha256": d.get("sha256"),
                   "version": d.get("version")}
        if cible == "reference":
            if ident not in refs:
                raise ValueError("Référence inconnue")
            statut = body.get("statut")
            if statut not in ("en_vigueur", "abroge"):
                raise ValueError("Statut à confirmer : en vigueur ou abrogé")
            if not doc:
                raise ValueError("Joignez le texte officiel (versé dans l'espace réglementaire) : c'est la pièce de la confirmation")
            titre_local = (body.get("titre_local") or "").strip()
            if refs[ident].get("pays") and refs[ident]["statut"] == "a_confirmer" and len(titre_local) < 10 and statut == "en_vigueur":
                raise ValueError("Indiquez l'intitulé exact du texte national (numéro et date)")
            label = f"{'Confirmation' if statut == 'en_vigueur' else 'Abrogation'} : {titre_local or refs[ident]['titre']}"
            extra = {"statut": statut, "titre_local": titre_local or None, "statut_pack": refs[ident]["statut"]}
        elif cible == "fiche":
            raw = contenu_brut(p)
            if ident not in raw:
                raise ValueError("Fiche inconnue")
            if len(com) < 20:
                raise ValueError("Précisez ce qui a été vérifié (20 caractères au moins)")
            label = f"Validation de la fiche « {ident} » du {p['nom']}"
            extra = {"statut": "validee", "empreinte": h(raw[ident])}
        else:
            raise ValueError("Cible inconnue (reference ou fiche)")
        oid = f"{pid}:{cible}:{ident}"
        cur = await self.store.get_object(KIND_VAL, oid) or {}
        if cur.get("demande_id"):
            raise ValueError("Une validation est déjà en attente pour cet élément")
        a = await self.store.create_approval({
            "id": new_id("act_"), "kind": "validation_reglementaire", "risk": "modere", "title": label[:200],
            "summary": (f"Pièce : « {doc['titre']} » (empreinte {str(doc.get('sha256'))[:12]}). " if doc else "")
                       + (f"Commentaire : {com}" if com else ""),
            "payload": {"pack": pid, "cible": cible, "ident": ident, "document": doc, "commentaire": com, **extra},
            "requested_by": user.get("name"), "assistant": "packs"})
        await self.store.put_object(KIND_VAL, oid, {**{k: v for k, v in cur.items() if k not in (
            "id", "owner", "created_at", "updated_at")}, "cible": cible, "ident": ident, "demande_id": a["id"]})
        await audit.record("pack.demande_validation", user.get("name"), oid, cible=cible)
        return a

    async def on_validation(self, approval):
        pl = approval.get("payload") or {}
        oid = f"{pl.get('pack')}:{pl.get('cible')}:{pl.get('ident')}"
        cur = await self.store.get_object(KIND_VAL, oid) or {}
        if cur.get("demande_id") != approval["id"]:
            return
        keep = {k: v for k, v in cur.items() if k not in ("id", "owner", "created_at", "updated_at")}
        keep["demande_id"] = None
        if approval["status"] != "approuvee":
            await self.store.put_object(KIND_VAL, oid, keep)
            return await audit.record("pack.validation_refusee", approval.get("decided_by"), oid)
        if pl["cible"] == "fiche" and h(contenu_brut(load(pl["pack"])).get(pl["ident"], "")) != pl.get("empreinte"):
            await self.store.put_object(KIND_VAL, oid, keep)  # la fiche a changé : on ne valide pas un autre contenu
            return await audit.record("pack.validation_annulee", "SOVRA", oid, motif="fiche modifiée depuis la demande")
        if pl.get("document"):
            d = next((x for x in await self.store.list_documents() if x["id"] == pl["document"]["id"]), None)
            if not d or d.get("sha256") != pl["document"].get("sha256"):
                await self.store.put_object(KIND_VAL, oid, keep)
                return await audit.record("pack.validation_annulee", "SOVRA", oid, motif="texte officiel modifié ou retiré")
        keep.update({k: pl.get(k) for k in ("statut", "titre_local", "document", "commentaire", "empreinte",
                                            "statut_pack")},
                    le=audit.now(), demande_par=approval.get("requested_by"), valide_par=approval.get("decided_by"))
        await self.store.put_object(KIND_VAL, oid, keep)
        await audit.record("pack.validation", approval.get("decided_by"), oid, statut=pl.get("statut"),
                           document=(pl.get("document") or {}).get("sha256"))
        await self.refresh(pl["pack"], self._user(pl["pack"], approval))
