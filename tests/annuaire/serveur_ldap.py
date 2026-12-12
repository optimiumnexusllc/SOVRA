"""Serveur LDAP réel (protocole LDAP v3 sur TCP, ldaptor) pour les tests de la recette de l'annuaire.

Mode « ad » : reproduit les comportements d'Active Directory qui font échouer les outils naïfs sur un grand
annuaire — documentés par Microsoft :
  • MaxPageSize = 1000 : sans pagination, une recherche s'arrête à 1000 résultats (sizeLimitExceeded) ;
  • contrôle de pagination (1.2.840.113556.1.4.319) : pages et cookie ;
  • MaxValRange = 1500 : un groupe de plus de 1500 membres est rendu par tranches « member;range=0-1499 » ;
  • règle LDAP_MATCHING_RULE_IN_CHAIN (1.2.840.113556.1.4.1941) : appartenance transitive (groupes imbriqués)
    évaluée par le serveur.
Ce n'est PAS Active Directory : c'est un banc qui en impose les limites au client.

En mode « ad », le serveur publie aussi ce qu'AD publie : RootDSE (contrôles, capacité « Active Directory »,
niveau fonctionnel) et la politique de requêtes (lDAPAdminLimits). SOVRA_TEST_MAXPAGE / SOVRA_TEST_MAXVAL
simulent une banque qui a modifié ses limites.

Usage : python3 serveur_ldap.py <port> <fichier.ldif> [ad] [interface]
"""
import os
import sys
import warnings

warnings.simplefilter("ignore")
from io import BytesIO

from ldaptor.inmemory import fromLDIFFile
from ldaptor.interfaces import IConnectedLDAPEntry
from ldaptor.protocols import pureldap
from ldaptor.protocols.ldap import distinguishedname, ldaperrors
from ldaptor.protocols.ldap.ldapserver import LDAPServer
from pyasn1.codec.ber import decoder, encoder
from pyasn1.type import namedtype, univ
from twisted.internet import defer, protocol, reactor
from twisted.python.components import registerAdapter

PAGINATION = "1.2.840.113556.1.4.319"
EN_CHAINE = "1.2.840.113556.1.4.1941"
MAX_PAGE = int(os.environ.get("SOVRA_TEST_MAXPAGE", "1000"))
MAX_VAL = int(os.environ.get("SOVRA_TEST_MAXVAL", "1500"))
MODE_AD = len(sys.argv) > 3 and sys.argv[3] == "ad"
INTERFACE = sys.argv[4] if len(sys.argv) > 4 else "127.0.0.1"
CONFIG = "CN=Configuration,DC=banque,DC=local"
POLITIQUE = "CN=Default Query Policy,CN=Query-Policies,CN=Directory Service,CN=Windows NT,CN=Services," + CONFIG


class Pagination(univ.Sequence):
    componentType = namedtype.NamedTypes(namedtype.NamedType("size", univ.Integer()),
                                         namedtype.NamedType("cookie", univ.OctetString()))


def _txt(v):
    return v.decode() if isinstance(v, bytes) else str(v)


def _en_chaine(f):
    """(DN du groupe, autres conditions) si le filtre porte la règle en chaîne d'AD, sinon (None, None)."""
    def est(x):
        return isinstance(x, pureldap.LDAPFilter_extensibleMatch) and x.matchingRule \
            and _txt(x.matchingRule.value) == EN_CHAINE
    if est(f):
        return _txt(f.matchValue.value).lower(), []
    if isinstance(f, pureldap.LDAPFilter_and):
        for x in f:
            if est(x):
                return _txt(x.matchValue.value).lower(), [y for y in f if y is not x]
    return None, None


class ServeurAD(LDAPServer):
    curseurs = {}

    def handle(self, msg):
        if MODE_AD and isinstance(msg.value, pureldap.LDAPSearchRequest):
            d = defer.ensureDeferred(self._recherche(msg))
            def erreur(f):
                sys.stderr.write(f.getTraceback())
                self.queue(msg.id, pureldap.LDAPSearchResultDone(resultCode=ldaperrors.other,
                                                                 errorMessage=f.getErrorMessage()))
            d.addErrback(erreur)
            return d
        return super().handle(msg)

    cache = {}

    async def _tous(self, base_dn):  # annuaire en lecture seule : chaque sous-arbre est lu une fois
        if base_dn.lower() in ServeurAD.cache:
            return ServeurAD.cache[base_dn.lower()]
        ServeurAD.cache[base_dn.lower()] = await self._lire(base_dn)
        return ServeurAD.cache[base_dn.lower()]

    async def _lire(self, base_dn):
        racine = IConnectedLDAPEntry(self.factory)
        base = await racine.lookup(distinguishedname.DistinguishedName(base_dn))
        out = []
        await base.search(filterObject=pureldap.LDAPFilter_present("objectClass"), callback=out.append)
        return out

    async def _recherche(self, msg):
        req = msg.value
        if req.baseObject == b"" and req.scope == pureldap.LDAP_SCOPE_baseObject:  # RootDSE, comme AD le publie
            self.queue(msg.id, pureldap.LDAPSearchResultEntry(objectName="", attributes=[
                ("supportedControl", [PAGINATION, "1.2.840.113556.1.4.417", "1.2.840.113556.1.4.801"]),
                ("supportedCapabilities", ["1.2.840.113556.1.4.800", "1.2.840.113556.1.4.1670"]),
                ("supportedLDAPVersion", ["3", "2"]), ("domainFunctionality", ["7"]),
                ("configurationNamingContext", [CONFIG]), ("defaultNamingContext", ["DC=banque,DC=local"])]))
            self.queue(msg.id, pureldap.LDAPSearchResultDone(resultCode=0))
            return
        if _txt(req.baseObject).lower() == POLITIQUE.lower():
            self.queue(msg.id, pureldap.LDAPSearchResultEntry(objectName=POLITIQUE, attributes=[
                ("lDAPAdminLimits", [f"MaxPageSize={MAX_PAGE}", f"MaxValRange={MAX_VAL}", "MaxQueryDuration=120",
                                     "MaxResultSetSize=262144", "MaxReceiveBuffer=10485760"])]))
            self.queue(msg.id, pureldap.LDAPSearchResultDone(resultCode=0))
            return
        taille, cookie = None, b""
        for c in msg.controls or []:
            if _txt(c[0]) == PAGINATION:
                v, _ = decoder.decode(c[2], asn1Spec=Pagination())
                taille, cookie = int(v["size"]), bytes(v["cookie"])
        if cookie:  # page suivante : résultat mémorisé (curseur)
            cle, debut = cookie.decode().split(":")
            entrees, debut = ServeurAD.curseurs[cle], int(debut)
        else:
            entrees, debut = await self._filtrer(req), 0
            cle = str(len(ServeurAD.curseurs))
            ServeurAD.curseurs[cle] = entrees
        await self._servir(msg, req, entrees, taille, cle, debut)

    async def _filtrer(self, req):
        entrees = await self._tous(_txt(req.baseObject))
        groupe, autres = _en_chaine(req.filter)
        if groupe:  # appartenance transitive évaluée côté serveur, comme AD
            tout = await self._tous(",".join(groupe.split(",")[-2:]))
            membres_de = {e.dn.getText().lower(): [_txt(x).lower() for x in e.get("member", [])] for e in tout}
            vus, pile = set(), [groupe]
            while pile:
                g = pile.pop()
                for x in membres_de.get(g, []):
                    if x not in vus:
                        vus.add(x)
                        pile.append(x)
            entrees = [e for e in entrees if e.dn.getText().lower() in vus and all(e.match(o) for o in autres)]
        else:
            entrees = [e for e in entrees if e.match(req.filter)]
        return entrees

    async def _servir(self, msg, req, entrees, taille, cle, debut):
        fin = debut + min(taille or MAX_PAGE, MAX_PAGE)
        page = entrees[debut:fin]
        attrs = [_txt(a) for a in req.attributes]
        for e in page:
            self.queue(msg.id, pureldap.LDAPSearchResultEntry(objectName=e.dn.getText(), attributes=self._attributs(e, attrs)))
        reste = fin < len(entrees)
        if taille is None:
            code = ldaperrors.LDAPSizeLimitExceeded.resultCode if reste else ldaperrors.Success.resultCode
            self.queue(msg.id, pureldap.LDAPSearchResultDone(resultCode=code))
            return
        val = Pagination()
        val["size"] = 0
        val["cookie"] = f"{cle}:{fin}".encode() if reste else b""
        rep = pureldap.LDAPMessage(pureldap.LDAPSearchResultDone(resultCode=0), id=msg.id,
                                   controls=[(PAGINATION.encode(), None, encoder.encode(val))])
        self.transport.write(rep.toWire())

    @staticmethod
    def _attributs(e, demandes):
        out = []
        for k in (demandes or [_txt(x) for x in e.keys()]):
            base, plage = (k.split(";range=") + [None])[:2]
            if base.lower() == "member" and "member" in e:
                vals = list(e["member"])
                a, b = (plage or "0-*").split("-")
                a = int(a)
                b = len(vals) - 1 if b == "*" else int(b)
                b = min(b, a + MAX_VAL - 1, len(vals) - 1)
                if len(vals) <= MAX_VAL and plage is None:
                    out.append(("member", vals))
                else:
                    fin = "*" if b >= len(vals) - 1 else str(b)
                    out.append((f"member;range={a}-{fin}", vals[a:b + 1]))
            elif base in e:
                out.append((base, list(e[base])))
        return out


class Fabrique(protocol.ServerFactory):
    protocol = ServeurAD

    def __init__(self, racine):
        self.racine = racine


registerAdapter(lambda f: f.racine, Fabrique, IConnectedLDAPEntry)
port, ldif = int(sys.argv[1]), open(sys.argv[2], "rb").read()
d = fromLDIFFile(BytesIO(ldif))
d.addCallback(lambda racine: reactor.listenTCP(port, Fabrique(racine), interface=INTERFACE))
d.addCallback(lambda _: print("PRET", flush=True))
reactor.run()
