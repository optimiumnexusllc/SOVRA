"""Diffusion hors console : courriel par un vrai échange SMTP (serveur de test), webhooks internes, refus des
adresses externes, contenu minimal, préférences, reprises puis échec, file jamais bloquante."""
import asyncio
import json
import socketserver
import threading

import httpx
import pytest

from app import diffusion, notifications, settings
from app.store import MemStore


class SMTPHandler(socketserver.StreamRequestHandler):
    def handle(self):
        w = lambda s: self.wfile.write((s + "\r\n").encode())  # noqa: E731
        w("220 smtp.banque.local")
        mail = {"rcpt": [], "data": ""}
        while True:
            line = self.rfile.readline().decode().strip()
            if not line:
                return
            cmd = line.split(" ")[0].upper()
            if cmd in ("EHLO", "HELO"):
                w("250 smtp.banque.local")
            elif cmd == "MAIL":
                w("250 OK")
            elif cmd == "RCPT":
                mail["rcpt"].append(line.split(":", 1)[1].strip("<> "))
                w("250 OK")
            elif cmd == "DATA":
                w("354 fin par .")
                buf = []
                while (l := self.rfile.readline().decode()) not in (".\r\n", ""):
                    buf.append(l)
                mail["data"] = "".join(buf)
                self.server.mails.append(dict(mail))
                w("250 OK")
            elif cmd == "QUIT":
                w("221 au revoir")
                return
            else:
                w("250 OK")


@pytest.fixture
def smtp():
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), SMTPHandler)
    srv.mails = []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()


def setup(monkeypatch, smtp=None, hooks=None, transport=None):
    cfg = {"courriel": {"actif": bool(smtp), "serveur": "127.0.0.1", "port": smtp.server_address[1] if smtp else 25,
                        "tls": "aucun", "expediteur": "sovra@banque.local", "contenu": "minimal"},
           "webhooks": hooks or []}
    monkeypatch.setattr(settings, "NOTIF_CONFIG", json.dumps(cfg))
    monkeypatch.setattr(settings, "DOMAIN", "sovra.banque.local")
    monkeypatch.setattr(diffusion, "HTTP", httpx.AsyncClient(transport=transport) if transport else None)
    diffusion._SEEN.clear()
    st = MemStore()
    monkeypatch.setattr(notifications, "STORE", st)
    return st


async def people(st):
    for sub, nom, email, roles in (("c1", "Conformité Un", "c1@banque.local", ["conformite"]),
                                   ("c2", "Conformité Deux", "c2@banque.local", ["conformite"]),
                                   ("k1", "Conseiller", "k1@banque.local", ["conseiller"])):
        await diffusion.remember(st, {"sub": sub, "name": nom, "email": email, "roles": roles})


def test_email_goes_to_role_members_with_minimal_content(monkeypatch, smtp):
    st = setup(monkeypatch, smtp)

    async def go():
        await people(st)
        await diffusion.set_prefs(st, "c2", False, [])  # c2 ne veut pas de courriel
        await notifications.notify("document.quarantaine", "Document en quarantaine : Note de change CL204871",
                                   "client Awa Diallo", roles=["conformite"], lien="connaissance", niveau="action",
                                   cle="q1")
        assert await diffusion.process(st) == 1
    asyncio.run(go())
    assert len(smtp.mails) == 1 and smtp.mails[0]["rcpt"] == ["c1@banque.local"]
    from email import message_from_string, policy
    msg = message_from_string(smtp.mails[0]["data"], policy=policy.default)
    body = msg.get_content()
    assert msg["Subject"] == "[SOVRA] Un document a été mis en quarantaine"
    assert "https://sovra.banque.local/#/connaissance" in body
    assert "CL204871" not in body + msg["Subject"] and "Awa" not in body  # contenu minimal : aucun détail métier


def test_levels_and_author_exclusion(monkeypatch, smtp):
    st = setup(monkeypatch, smtp)

    async def go():
        await people(st)
        await notifications.notify("retour.negatif", "x", roles=["conformite"], niveau="info", cle="i1")  # niveau non souscrit
        await notifications.notify("decision.a_signer", "À signer", roles=["conformite"], niveau="action",
                                   exclure="Conformité Un", cle="s1")  # l'auteur n'est pas prévenu de sa propre demande
        await diffusion.process(st)
    asyncio.run(go())
    assert [m["rcpt"] for m in smtp.mails] == [["c2@banque.local"]]


def test_webhooks_internal_external_and_retries(monkeypatch):
    sent = []
    state = {"fail": 2}

    def handler(req):
        if req.url.host == "chat.banque.local" and state["fail"]:
            state["fail"] -= 1
            return httpx.Response(503)
        sent.append((req.url.host, json.loads(req.content)))
        return httpx.Response(200)
    hooks = [{"nom": "Mattermost", "url_env": "MM_URL", "format": "texte", "roles": ["conformite"],
              "niveaux": ["critique", "action"], "contenu": "detaille"},
             {"nom": "Teams", "url_env": "TEAMS_URL", "format": "teams", "niveaux": ["critique"]},
             {"nom": "Teams autorisé", "url_env": "TEAMS_URL", "format": "teams", "niveaux": ["critique"],
              "autoriser_hors_site": True, "contenu": "detaille"}]
    monkeypatch.setenv("MM_URL", "https://chat.banque.local/hooks/abc")
    monkeypatch.setenv("TEAMS_URL", "https://banque.webhook.office.com/xyz")
    st = setup(monkeypatch, hooks=hooks, transport=httpx.MockTransport(handler))

    async def go():
        await notifications.notify("audit.anomalie", "Journal : 2 anomalies (maillon 11)", "à examiner",
                                   roles=["conformite"], lien="conformite", niveau="critique", cle="a1")
        for _ in range(3):  # 1er passage : 503 ; tentatives suivantes dues plus tard → on avance l'horloge
            await diffusion.process(st)
            for e in await st.list_objects("envoi", 10):
                if e["statut"] == "a_envoyer":
                    await st.put_object("envoi", e["id"], {**{k: v for k, v in e.items() if k not in (
                        "id", "owner", "created_at", "updated_at")}, "prochaine": "2000-01-01T00:00:00+00:00"})
        return {e["destinataire"]: e for e in await st.list_objects("envoi", 10)}
    envois = asyncio.run(go())
    assert envois["0"]["statut"] == "envoye" and envois["0"]["tentatives"] == 2  # interne : réessayé puis envoyé
    assert envois["1"]["statut"] == "refuse" and "souveraineté" in envois["1"]["detail"]  # externe sans autorisation
    assert envois["2"]["statut"] == "envoye" and envois["2"]["detail"] == "contenu minimal (hors site)"
    mm = next(b for h, b in sent if h == "chat.banque.local")
    teams = next(b for h, b in sent if h.endswith("office.com"))
    assert "maillon 11" in mm["text"]  # interne et « detaille » : le titre est transmis
    assert "maillon 11" not in json.dumps(teams) and teams["@type"] == "MessageCard"  # hors site : minimal forcé


def test_permanent_failure_after_six_attempts_never_blocks(monkeypatch):
    st = setup(monkeypatch, hooks=[{"url_env": "MM_URL", "niveaux": ["critique"]}],
               transport=httpx.MockTransport(lambda r: httpx.Response(502)))
    monkeypatch.setenv("MM_URL", "http://10.0.0.9/hook")

    async def go():
        nid = await notifications.notify("slo.alerte", "x", roles=["sovra-admin"], niveau="critique", cle="z")
        assert nid  # la notification existe même si la diffusion échoue
        for _ in range(7):
            await diffusion.process(st)
            for e in await st.list_objects("envoi", 10):
                if e["statut"] == "a_envoyer":
                    await st.put_object("envoi", e["id"], {**{k: v for k, v in e.items() if k not in (
                        "id", "owner", "created_at", "updated_at")}, "prochaine": "2000-01-01T00:00:00+00:00"})
        return (await st.list_objects("envoi", 10))[0]
    e = asyncio.run(go())
    assert e["statut"] == "echec" and e["tentatives"] == 6 and "502" in e["detail"]


def test_render_refuses_secrets_in_yaml():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
    import render
    with pytest.raises(SystemExit, match="secret"):
        render.notif_cfg({"notifications": {"webhooks": [{"url": "https://chat.banque.local/hooks/abc"}]}})
    with pytest.raises(SystemExit, match="secret"):
        render.notif_cfg({"notifications": {"courriel": {"mot_de_passe": "x"}}})
    ok = render.notif_cfg({"notifications": {"webhooks": [{"url_env": "MM", "niveaux": ["critique"]}]}})
    assert ok["webhooks"] == [{"url_env": "MM", "niveaux": ["critique"]}]


def test_single_sender_and_stable_message_id(monkeypatch, smtp):
    st = setup(monkeypatch, smtp)

    async def go():
        await people(st)
        await notifications.notify("decision.a_signer", "À signer", roles=["conformite"], niveau="action", cle="m1")
        envois = await st.list_objects("envoi", 10)
        autre = envois[0]  # pris par une autre instance (bail en cours) : cette instance ne doit pas l'envoyer
        await st.put_object("envoi", autre["id"], {**{k: v for k, v in autre.items() if k not in (
            "id", "owner", "created_at", "updated_at")}, "bail": {"instance": "autre:1", "expire": "2999-01-01T00:00:00+00:00"}})
        assert await diffusion.process(st) == len(envois) - 1
        return autre["id"], {e["id"] for e in envois} - {autre["id"]}
    pris, envoyes = asyncio.run(go())
    from email import message_from_string, policy
    ids = {message_from_string(m["data"], policy=policy.default)["Message-ID"] for m in smtp.mails}
    assert ids == {f"<{i}@sovra.banque.local>" for i in envoyes} and f"<{pris}@sovra.banque.local>" not in ids


def _expire(st, e, **kw):
    return st.put_object("envoi", e["id"], {**{k: v for k, v in e.items() if k not in (
        "id", "owner", "created_at", "updated_at")}, **kw})


def test_two_phase_and_interrupted_sends_follow_channel_policy(monkeypatch, smtp):
    sent = []
    st = setup(monkeypatch, smtp, hooks=[{"url_env": "MM_URL", "niveaux": ["critique"]}],
               transport=httpx.MockTransport(lambda r: sent.append(r) or httpx.Response(200)))
    monkeypatch.setenv("MM_URL", "https://chat.banque.local/hooks/a")
    seen = {}
    real = diffusion.deliver

    async def spy(e):  # pendant la transmission, l'envoi est déjà marqué « en_cours » (bail)
        seen[e["canal"]] = (await st.get_object("envoi", e["id"]))["statut"]
        return await real(e)
    monkeypatch.setattr(diffusion, "deliver", spy)

    async def go():
        await people(st)
        await notifications.notify("audit.anomalie", "x", roles=["conformite"], niveau="critique", cle="i1")
        envois = await st.list_objects("envoi", 10)
        for e in envois:  # simule un arrêt de l'instance en pleine transmission
            await _expire(st, e, statut="en_cours", bail={"instance": "morte:1", "expire": "2000-01-01T00:00:00+00:00"})
        await diffusion.process(st)  # reprise : webhook signalé, courriels remis en file…
        await diffusion.process(st)  # …et renvoyés au passage suivant
        return {e["canal"] + e["destinataire"]: e for e in await st.list_objects("envoi", 10)}
    r = asyncio.run(go())
    wh = r["webhook0"]
    assert wh["statut"] == "incertain" and "non renvoyé" in wh["detail"] and not sent  # webhook : aucun doublon
    mails = [v for k, v in r.items() if k.startswith("courriel")]
    assert mails and all(m["statut"] == "envoye" for m in mails)  # courriel : renvoyé (même Message-ID)
    assert seen["courriel"] == "en_cours"


def test_ambiguous_failure_is_not_retried_but_safe_failure_is(monkeypatch):
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if req.url.host == "lent.banque.local":
            raise httpx.ReadTimeout("délai dépassé après l'envoi", request=req)
        raise httpx.ConnectError("connexion refusée", request=req)
    hooks = [{"url_env": "LENT", "niveaux": ["critique"]}, {"url_env": "BAS", "niveaux": ["critique"]},
             {"url_env": "LENT", "niveaux": ["critique"], "si_incertain": "renvoyer"}]
    st = setup(monkeypatch, hooks=hooks, transport=httpx.MockTransport(handler))
    monkeypatch.setenv("LENT", "https://lent.banque.local/h")
    monkeypatch.setenv("BAS", "https://bas.banque.local/h")

    async def go():
        await notifications.notify("slo.alerte", "x", roles=["sovra-admin"], niveau="critique", cle="a")
        await diffusion.process(st)
        return {e["destinataire"]: e for e in await st.list_objects("envoi", 10)}
    r = asyncio.run(go())
    assert r["0"]["statut"] == "incertain" and "ReadTimeout" in r["0"]["detail"]     # a pu partir : pas renvoyé
    assert r["1"]["statut"] == "a_envoyer" and r["1"]["tentatives"] == 1              # rien n'est parti : retenté
    assert r["2"]["statut"] == "a_envoyer" and "doublon possible" in r["2"]["detail"]  # politique « renvoyer »


def test_manual_resend(monkeypatch):
    st = setup(monkeypatch, hooks=[{"url_env": "MM", "niveaux": ["critique"]}],
               transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    monkeypatch.setenv("MM", "http://10.1.1.1/h")

    async def go():
        await notifications.notify("slo.alerte", "x", roles=["sovra-admin"], niveau="critique", cle="b")
        e = (await st.list_objects("envoi", 10))[0]
        await _expire(st, e, statut="incertain")
        await diffusion.resend(st, e["id"], {"name": "Admin"})
        await diffusion.process(st)
        e = await st.get_object("envoi", e["id"])
        with pytest.raises(ValueError):
            await diffusion.resend(st, e["id"], {"name": "Admin"})  # déjà envoyé : refusé
        return e
    e = asyncio.run(go())
    assert e["statut"] == "envoye"
