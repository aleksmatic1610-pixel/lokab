#!/usr/bin/env python3
"""Le serveur de Lokab : la page, les comptes, le parc et les ordres pour la centrale.

Sur le Mac, il n'écoute que sur ce Mac (127.0.0.1). Sur le Raspberry, POSTE_ADRESSE l'ouvre au
réseau : le Wi-Fi qu'il émet et, par le câble, celui de la maison. Il ne va sur Internet que pour chercher
une mise à jour, quand un admin le demande.
Usage : serveur.py [port] [dossier des données]
"""
import base64
import gzip
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import ssl
import sys
import threading
import time
import unicodedata
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

import acces
import console
import journal
import maj
import parc
import reseau
import wifi
import z21

ICI = os.path.dirname(os.path.abspath(__file__))
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8321
DONNEES = sys.argv[2] if len(sys.argv) > 2 else os.path.join(ICI, "donnees")
FICHIER = os.path.join(DONNEES, "comptes.json")
ADRESSE = os.environ.get("POSTE_ADRESSE", "127.0.0.1")
PORT_TLS = int(os.environ.get("POSTE_TLS") or (443 if PORT == 80 else 0))  # la même page, chiffrée ; 0 : pas de cadenas
CHAMPS = re.compile(r"^(n|sav|cfg\.[a-zA-Z]{1,12})$")  # ce que chacun change dans son propre compte
COMPTES_MAX = 60
CSP = ("default-src 'self'; script-src %s; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self' data: blob:; "
       "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
ID = re.compile(r"^[\w-]{1,40}$")
MAX = 3_000_000
MAX_ENVOI = 60_000_000  # tout un parc avec ses photos
MAX_CFG = 4_000_000  # les réglages d'un compte
LIBRE = 300_000_000  # place toujours gardée sur la carte SD
ENVOIS = os.path.join(DONNEES, "envois")
LOCOS = os.environ.get("POSTE_LOCOS") or os.path.join(ICI, "maquette", "locos")
verrou = threading.Lock()
centrale = None  # la vraie Z21, si son adresse est donnée
cadenas = None  # le serveur chiffré, s'il a pu démarrer
presence = {}  # id du compte : (dernier signe de vie, appareil)


def lire():
    try:
        with open(FICHIER, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return []


def ecrire(liste):
    """Écrit à côté puis remplace : une coupure ne laisse jamais un fichier à moitié écrit."""
    os.makedirs(DONNEES, exist_ok=True)
    tmp = FICHIER + ".tmp"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(liste, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, FICHIER)


def photos():
    """La banque : toute image posée dans maquette/locos y apparaît, sous le nom de son fichier."""
    try:
        return sorted(unicodedata.normalize("NFC", f) for f in os.listdir(LOCOS)
                      if not f.startswith(".") and f.lower().endswith((".webp", ".png", ".jpg", ".jpeg")))
    except FileNotFoundError:
        return []


def compte(i):
    return next((c for c in comptes if c["id"] == i), None)


def range_envois():
    """Oublie les réponses d'hier et les envois en trop, avec leur contenu."""
    t = time.time()
    for c in comptes:
        if c.get("boi"):
            c["boi"] = [m for m in c["boi"] if not m.get("r") or t - m.get("rt", 0) < 86400][:30]
    gardes = {m["id"] + ".json" for c in comptes for m in c.get("boi") or []}
    if os.path.isdir(ENVOIS):
        for f in os.listdir(ENVOIS):
            if f not in gardes:
                os.remove(os.path.join(ENVOIS, f))


def sorte(d):
    """Le type est lu dans l'image elle-même, jamais cru sur parole."""
    if d[:4] == b"RIFF" and d[8:12] == b"WEBP":
        return ".webp"
    if d[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if d[:3] == b"\xff\xd8\xff":
        return ".jpg"
    return None


def admins():
    """Un admin a toujours un code : sans code, n'importe qui pourrait prendre sa place."""
    return [c for c in comptes if c.get("ad") and acces.a_code(c)]


def prepare():
    """Au démarrage : code oublié rendu par la carte SD, puis les admins sans code redeviennent invités s'il en reste un avec un code."""
    c = acces.oubli(comptes, DONNEES)
    if c:
        sessions.chasse(c["id"])
        print("code remis à zéro depuis la carte SD", flush=True)
        for x in comptes:  # il doit pouvoir choisir un nouveau code en restant admin
            x["rendu"] = x is c
    ch = bool(c)
    for x in comptes if admins() else []:
        if x.get("ad") and not acces.a_code(x) and not x.get("rendu"):
            x["ad"], ch = False, True
    if ch:
        ecrire(comptes)


def nom_libre(n, i=None):
    return not any(c["id"] != i and c.get("n", "").casefold() == n.casefold() for c in comptes)


def place(n):
    """Reste-t-il de la place ? Une carte SD pleine ferait perdre les prochains réglages."""
    return shutil.disk_usage(DONNEES).free > LIBRE + n


class Page:
    """La page, préparée une fois : compressée, avec l'empreinte de son script. Un script glissé ailleurs dans la page ne s'exécute pas."""
    def __init__(self):
        self.s, self.v = None, threading.Lock()

    def lis(self):
        f = os.path.join(ICI, "maquette", "index.html")
        s = os.stat(f)
        with self.v:
            if self.s != (s.st_mtime_ns, s.st_size):
                with open(f, "rb") as g:
                    self.brut = g.read()
                self.gz = gzip.compress(self.brut, 9, mtime=0)
                L = re.findall(rb"<script>(.*?)</script>", self.brut, re.S)
                self.csp = CSP % " ".join(["'self'"] + [f"'sha256-{base64.b64encode(hashlib.sha256(x).digest()).decode()}'" for x in L])
                # change à chaque nouvelle page : les appareils ouverts se rechargent d'eux-mêmes
                self.version = hashlib.sha256(self.brut).hexdigest()[:12]
                self.marque = '"' + self.version
                self.s = (s.st_mtime_ns, s.st_size)
            return self


page = Page()
comptes = lire()
sessions = acces.Sessions(DONNEES)
essais = acces.Essais()
locos = parc.Parc(DONNEES)
cahier = journal.Journal(DONNEES)
reseaux = wifi.Wifi()
versions = maj.Maj(DONNEES)
terminal = console.Console(reseaux, cahier)


class Serveur(SimpleHTTPRequestHandler):
    timeout = 60  # une connexion muette ne reste pas ouverte
    server_version, sys_version, path = "Lokab", "", ""

    def __init__(self, *a, **k):
        super().__init__(*a, directory=os.path.join(ICI, "maquette"), **k)

    def translate_path(self, path):
        """Le dossier des photos peut être rangé ailleurs que la page."""
        p = super().translate_path(path)
        ici = os.path.join(ICI, "maquette", "locos")
        return LOCOS + p[len(ici):] if p.startswith(ici + os.sep) else p

    def log_message(self, *a):
        pass

    def end_headers(self):
        # photos et polices : gardées par le navigateur, qui demande seulement si elles ont changé
        fixe = self.command in ("GET", "HEAD") and not self.path.startswith("/api/")
        self.send_header("Cache-Control", "no-cache" if fixe else "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", page.lis().csp)
        super().end_headers()

    def rend(self, code, objet, **entetes):
        corps = json.dumps(objet, ensure_ascii=False).encode()
        if code >= 400:
            cahier.note("technique", f"{code} {self.command} {self.path.split('?')[0][:80]} {objet.get('erreur', '') if isinstance(objet, dict) else ''}")
        self.send_response(code)
        for k, v in entetes.items():
            self.send_header(k.replace("_", "-"), v)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(corps)))
        self.end_headers()
        self.wfile.write(corps)

    def moi(self):
        """Le compte de cet appareil, d'après son cookie. À appeler avec le verrou."""
        return compte(sessions.qui(self.headers.get("Cookie"), self.sur()))

    def sur(self):
        """Vrai si la demande est arrivée chiffrée."""
        return isinstance(self.connection, ssl.SSLSocket)

    def admin(self, c):
        return bool(c and c.get("ad") and acces.a_code(c))

    def corps(self, maxi):
        """Le contenu envoyé, ou None si la demande a déjà été refusée."""
        try:
            n = int(self.headers.get("Content-Length", 0))
        except ValueError:
            n = -1
        if not 0 <= n <= maxi:
            self.close_connection = True
            self.rend(413, {"erreur": "trop gros"})
            return None
        return self.rfile.read(n)

    def objet(self, maxi=3000):
        b = self.corps(maxi)
        if b is None or not self.permis():
            return None
        try:
            d = json.loads(b)
            if self.headers.get("X-Poste") != "1" or not isinstance(d, dict):
                raise ValueError
            return d
        except ValueError:
            self.rend(400, {"erreur": "demande invalide"})
            return None

    def permis(self):
        """Un autre site ouvert dans le navigateur ne doit pas pouvoir lire ou changer les comptes."""
        o, h = self.headers.get("Origin"), (self.headers.get("Host") or "").lower()
        ok = reseau.hote_ok(h, self.connection.getsockname()[0], self.server.server_address[1]) \
            and (o is None or o.lower() == f"http{'s' if self.sur() else ''}://{h}")
        if not ok:
            self.rend(403, {"erreur": "refusé"})
        return ok

    def list_directory(self, path):
        self.send_error(404)

    def do_HEAD(self):
        self.entree() if self.path.split("?")[0] in ("/", "/index.html") else super().do_HEAD()

    def entree(self):
        p = page.lis()
        z = "gzip" in (self.headers.get("Accept-Encoding") or "")
        # l'appareil a déjà cette page : on le lui dit au lieu de la renvoyer
        marque = p.marque + ('-z"' if z else '"')
        if marque in [m.strip().removeprefix("W/") for m in (self.headers.get("If-None-Match") or "").split(",")]:
            self.send_response(304)
            self.send_header("ETag", marque)
            self.send_header("Vary", "Accept-Encoding")
            return self.end_headers()
        self.send_response(200)
        self.send_header("ETag", marque)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Vary", "Accept-Encoding")
        if z:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(p.gz if z else p.brut)))
        self.end_headers()
        if self.command == "GET":
            self.wfile.write(p.gz if z else p.brut)

    def do_GET(self):
        if self.path.split("?")[0] in ("/", "/index.html"):
            return self.entree()
        if not self.path.startswith("/api/"):
            return super().do_GET()
        if not self.permis():
            return
        if self.path == "/api/photos":
            return self.rend(200, photos()) if self.connu() else None
        if self.path == "/api/z21":
            return self.rend(200, {"actif": bool(centrale), **(centrale.resume() if centrale else {})})
        if self.path == "/api/version":
            return self.rend(200, {"v": maj.VERSION})
        if self.path == "/api/maj":
            with verrou:
                c = self.moi()
            if c is None:
                return self.rend(403, {"erreur": "pas connecté"})
            return self.rend(200, versions.etat(self.admin(c)))
        m = re.match(r"^/api/journal(/traces)?(?:\?(apres|minutes)=(\d{1,9}))?$", self.path)
        if m:
            with verrou:
                ok = self.admin(self.moi())
            if not ok:
                return self.rend(403, {"erreur": "réservé aux admins"})
            n = int(m[3] or 0)
            if m[1]:
                return self.rend(200, {"t": reseaux.traces(max(1, min(100_000, n)))})
            return self.rend(200, cahier.donne(minutes=n) if m[2] == "minutes" else cahier.donne(n, maxi=400))
        m = re.match(r"^/api/console\?num=(\d{1,9})&n=(\d{1,12})$", self.path)
        if m:
            with verrou:
                c = self.moi()
            if not self.admin(c):
                return self.rend(403, {"erreur": "réservé aux admins"})
            r = terminal.lis(c["id"], int(m[1]), int(m[2]))
            return self.rend(200, {**(r or {"ouverte": False, "num": 0, "n": 0, "d": "", "neuf": False}), "cadenas": bool(cadenas)})
        if self.path == "/api/wifi":
            with verrou:
                c = self.moi()
            if c is None:
                return self.rend(403, {"erreur": "pas connecté"})
            return self.rend(200, {**reseaux.etat(self.admin(c)), "maison": reseau.maison(), "cadenas": bool(cadenas)})
        m = re.match(r"^/api/parc(?:\?cle=([0-9a-f]{8})&depuis=(\d{1,12}))?$", self.path)
        if m:
            with verrou:
                c = self.moi()
            if c is None:
                return self.rend(403, {"erreur": "pas connecté"})
            return self.rend(200, locos.lis(m[1] or "", int(m[2] or 0)))
        m = re.match(r"^/api/envois/([0-9a-f]{12})$", self.path)
        if m:
            with verrou:
                c = self.moi()
                ok = c and any(x["id"] == m[1] for x in c.get("boi") or [])
            try:
                if not ok:
                    raise FileNotFoundError
                with open(os.path.join(ENVOIS, m[1] + ".json"), encoding="utf-8") as f:
                    return self.rend(200, {"t": f.read()})
            except FileNotFoundError:
                return self.rend(404, {"erreur": "envoi inconnu"})
        if self.path != "/api/comptes":
            return self.rend(404, {"erreur": "inconnu"})
        t = time.time()
        with verrou:
            c = self.moi()
            m = c and c["id"]
            if c:
                presence[m] = (t, re.sub(r"[^\w ]", "", self.headers.get("X-App", ""))[:20])
            L = [self.montre(x, m, t) for x in comptes]
        self.rend(200, L, X_Parc=locos.numero(), X_Page=page.lis().version)

    def montre(self, c, m, t):
        """Ce qu'on dit d'un compte. Sans être entré : juste de quoi choisir son nom. La config et les messages restent à leur propriétaire."""
        o = {"id": c["id"], "n": c.get("n", ""), "ad": bool(c.get("ad")), "c": acces.a_code(c), "dem": bool(c.get("dem"))}
        if m is None:
            return o
        v, app = presence.get(c["id"], (0, ""))
        o.update(vuT=v or c.get("vuT", 0), li=t - v < 10, app=app)
        if c["id"] == m:
            o.update(moi=True, cfg=c.get("cfg") or {}, boi=c.get("boi") or [])
        else:
            o["boi"] = [x for x in c.get("boi") or [] if x.get("deI") == m]
        return o

    def cible(self):
        m = re.match(r"^/api/comptes/([^/?]+)$", self.path)
        if not self.permis():
            return None
        if not m or not ID.match(m[1]) or self.headers.get("X-Poste") != "1":
            self.rend(400, {"erreur": "demande invalide"})
            return None
        return m[1]

    def do_POST(self):
        """/api/envois : déposer chez des personnes. /api/envois/<id> : accepter, refuser, ou revenir en arrière."""
        if self.path.startswith("/api/z21"):
            return self.conduite()
        if self.path in ("/api/wifi/cherche", "/api/wifi/relie", "/api/wifi/mdp", "/api/wifi/coupe", "/api/wifi/oublie", "/api/wifi/borne", "/api/wifi/change"):
            return self.wifi()
        if self.path in ("/api/maj/cherche", "/api/maj/installe", "/api/maj/revient"):
            return self.maj(self.path.rsplit("/", 1)[1]) if self.objet() is not None else None
        if self.path in ("/api/console/ouvre", "/api/console/tape", "/api/console/taille", "/api/console/ferme"):
            return self.console(self.path.rsplit("/", 1)[1])
        if self.path in ("/api/raspberry/eteint", "/api/raspberry/redemarre"):
            return self.raspberry(self.path.rsplit("/", 1)[1])
        if self.path in ("/api/entre", "/api/sors", "/api/code", "/api/comptes"):
            return self.porte()
        m = re.match(r"^/api/comptes/([\w-]{1,40})/enleve-code$", self.path)
        if m:
            return self.enleve(m[1])
        m = re.match(r"^/api/envois(?:/([\w-]{1,40}))?$", self.path)
        if not self.connu():
            return
        corps = self.corps(MAX_ENVOI)
        if corps is None:
            return
        if not self.permis():
            return
        if not m or self.headers.get("X-Poste") != "1":
            return self.rend(400, {"erreur": "demande invalide"})
        try:
            d = json.loads(corps)
            if m[1]:
                ok = d["r"] in ("ok", "non", None)
            else:
                ok = (isinstance(d["t"], str) and isinstance(d["nom"], str) and 0 < len(d["nom"]) <= 80
                      and d["g"] in ("aff", "loco") and type(d["n"]) is int and isinstance(d["pour"], list) and d["pour"])
            if not ok:
                raise ValueError
        except (ValueError, KeyError, TypeError):
            return self.rend(400, {"erreur": "contenu invalide"})
        with verrou:
            moi = self.moi()
            if moi is None:
                return self.rend(403, {"erreur": "compte inconnu"})
            if m[1]:
                x = next((x for x in moi.get("boi") or [] if x["id"] == m[1]), None)
                if x is None:
                    return self.rend(404, {"erreur": "envoi inconnu"})
                x.pop("r", None)
                x.pop("rt", None)
                if d["r"]:
                    x.update(r=d["r"], rt=time.time())
            else:
                Q = [c for c in comptes if c["id"] in d["pour"]]
                if not Q:
                    return self.rend(410, {"erreur": "plus personne"})
                if not place(len(corps) * len(Q)):
                    return self.rend(507, {"erreur": "carte SD pleine"})
                os.makedirs(ENVOIS, exist_ok=True)
                for c in Q:
                    i = secrets.token_hex(6)
                    with open(os.path.join(ENVOIS, i + ".json"), "w", encoding="utf-8") as f:
                        f.write(d["t"])
                    c["boi"] = [{"id": i, "de": moi.get("n", ""), "deI": moi["id"], "q": time.strftime("%H:%M"),
                                 "nom": d["nom"], "g": d["g"], "n": d["n"]}] + (c.get("boi") or [])
                range_envois()
            ecrire(comptes)
        self.rend(200, {"ok": True})

    def connu(self):
        """Refuse sans lire la suite quand l'appareil n'est pas entré."""
        with verrou:
            ok = self.moi() is not None
        if not ok:
            self.close_connection = True
            self.rend(403, {"erreur": "pas connecté"})
        return ok

    def porte(self):
        """Entrer, sortir, créer son compte, changer son code."""
        d = self.objet(300_000)
        if d is None:
            return
        ck = self.headers.get("Cookie")
        if self.path == "/api/sors":
            with verrou:
                c = self.moi()
                if c:
                    terminal.ferme(c["id"])  # en partant, on ne laisse pas une session ouverte derrière soi
                return self.rend(200, {"ok": True}, Set_Cookie=sessions.ferme(ck, self.sur()))
        with verrou:
            if self.path == "/api/entre":
                c = compte(d.get("id") if isinstance(d.get("id"), str) else None)
                if c is None:
                    return self.rend(410, {"erreur": "compte supprimé"})
                if acces.a_code(c):
                    if not self.code(c, d.get("code")):
                        return
                sessions.ferme(ck, self.sur())
                return self.rend(200, {"id": c["id"]}, Set_Cookie=sessions.ouvre(c["id"], self.sur()))
            code = d.get("code") or None
            if code is not None and not (isinstance(code, str) and acces.CODE.match(code)):
                return self.rend(400, {"erreur": "code invalide"})
            if self.path == "/api/comptes":
                n = d.get("n").strip() if isinstance(d.get("n"), str) else ""
                premier = not any(c.get("ad") for c in comptes)
                if not 0 < len(n) <= 20 or (premier and not code):
                    return self.rend(400, {"erreur": "contenu invalide"})
                if not nom_libre(n):
                    return self.rend(409, {"erreur": "nom déjà pris"})
                if len(comptes) >= COMPTES_MAX:
                    return self.rend(409, {"erreur": "trop de comptes"})
                c = {"id": secrets.token_hex(5), "n": n, "ad": premier, "cfg": {}}
                acces.pose_code(c, code)
                comptes.insert(0, c)
                ecrire(comptes)
                sessions.ferme(ck, self.sur())
                return self.rend(200, {"id": c["id"]}, Set_Cookie=sessions.ouvre(c["id"], self.sur()))
            c = self.moi()
            if c is None:
                return self.rend(403, {"erreur": "pas connecté"})
            if acces.a_code(c) and not self.code(c, d.get("avant")):
                return
            if code is None and c.get("ad"):
                return self.rend(409, {"erreur": "un admin garde un code"})
            acces.pose_code(c, code)
            c.pop("rendu", None)
            ecrire(comptes)
            sessions.chasse(c["id"], ck, self.sur())
            self.rend(200, {"ok": True})

    def code(self, c, code):
        a = essais.attente(c["id"])
        if a:
            self.rend(429, {"attends": a})
            return False
        if acces.bon_code(c, code):
            essais.bon(c["id"])
            return True
        essais.rate(c["id"])
        self.rend(403, {"erreur": "mauvais code", "attends": essais.attente(c["id"])})
        return False

    def enleve(self, i):
        """Un admin enlève le code oublié de quelqu'un, qui redevient invité et choisira un nouveau code."""
        if self.objet() is None:
            return
        with verrou:
            m, c = self.moi(), compte(i)
            if not self.admin(m) or c is m:
                return self.rend(403, {"erreur": "réservé aux admins"})
            if c is None:
                return self.rend(410, {"erreur": "compte supprimé"})
            acces.pose_code(c, None)
            c["ad"] = False
            terminal.ferme(i)
            essais.bon(i)
            sessions.chasse(i)
            ecrire(comptes)
        self.rend(200, {"ok": True})

    def conduite(self):
        """/api/z21 : ordres d'un appareil et état des locos. /api/z21/stop, coupe, marche : pour tout le réseau."""
        try:
            n = int(self.headers.get("Content-Length", 0))
        except ValueError:
            n = 0
        if not 0 <= n <= 50_000:
            self.close_connection = True
            return self.rend(413, {"erreur": "trop gros"})
        corps = self.rfile.read(n)
        if not self.permis():
            return
        if self.headers.get("X-Poste") != "1":
            return self.rend(400, {"erreur": "demande invalide"})
        if self.path in ("/api/z21/adresse", "/api/z21/cv", "/api/z21/cherche"):
            return self.reglage(corps)
        if centrale is None:
            return self.rend(404, {"erreur": "pas de centrale"})
        g = {"/api/z21/stop": "stop", "/api/z21/coupe": "coupe", "/api/z21/marche": "marche"}.get(self.path)
        with verrou:
            c = self.moi()
        if g:
            # arrêter est permis à tous, remettre en marche seulement à quelqu'un de connu
            if g == "marche" and c is None:
                return self.rend(403, {"erreur": "compte inconnu"})
            if g == "marche" and centrale.cvi:
                return self.rend(409, {"erreur": "réglage en cours"})
            centrale.general(g)
            return self.rend(200, centrale.resume())
        if self.path != "/api/z21":
            return self.rend(404, {"erreur": "inconnu"})
        try:
            d = json.loads(corps)
            if not isinstance(d, dict):
                raise ValueError
            if c is None:
                # appareil déconnecté (code changé, compte supprimé) : ses trains s'arrêtent, même s'il parle encore
                with centrale.v:
                    if str(d.get("i")) in centrale.app:
                        centrale.oublie(str(d.get("i")))
            if d.get("l") and c is None:
                return self.rend(403, {"erreur": "compte inconnu"})
            r = centrale.echange(str(d.get("i")), (c or {}).get("n", ""), d)
        except (ValueError, TypeError, KeyError):
            return self.rend(400, {"erreur": "contenu invalide"})
        self.rend(200, r)

    def parc(self):
        """PATCH /api/parc : changer des locos."""
        if not self.connu():
            return
        corps = self.corps(MAX_ENVOI)
        if corps is None or not self.permis():
            return
        if self.headers.get("X-Poste") != "1":
            return self.rend(400, {"erreur": "demande invalide"})
        with verrou:
            c = self.moi()
        if c is None:
            return self.rend(403, {"erreur": "pas connecté"})
        try:
            d = json.loads(corps)
            if not isinstance(d, dict):
                raise ValueError
            if not place(len(corps)):
                return self.rend(507, {"erreur": "carte SD pleine"})
            roule = lambda a: bool(centrale and (centrale.locos.get(a) or {}).get("v"))
            self.rend(200, locos.change(d, self.admin(c), roule))
        except parc.Refus as e:
            self.rend(e.args[0], {"erreur": e.args[1]})
        except (ValueError, TypeError, KeyError):
            self.rend(400, {"erreur": "contenu invalide"})

    def wifi(self):
        """Réservé aux admins : chercher les réseaux, relier, couper ou oublier celui de la centrale, relire un mot de passe enregistré.
        borne et change : le Wi-Fi que le Raspberry émet lui-même."""
        d = self.objet()
        if d is None:
            return
        with verrou:
            if not self.admin(self.moi()):
                return self.rend(403, {"erreur": "réservé aux admins"})
        n, m = d.get("n"), d.get("m")
        if self.path not in ("/api/wifi/cherche", "/api/wifi/coupe", "/api/wifi/borne") and not (isinstance(n, str) and 0 < len(n) <= 32) or not (m is None or isinstance(m, str) and len(m) <= 64):
            return self.rend(400, {"erreur": "contenu invalide"})
        if self.path == "/api/wifi/borne":
            return self.rend(200, {"m": reseaux.mdp(None)})
        if self.path == "/api/wifi/mdp":
            return self.rend(200, {"m": reseaux.mdp(n)})
        # le lien avec la centrale va se couper : un train lancé ne pourrait plus être arrêté
        if centrale and (centrale.cvi or any(l.get("v") for l in list(centrale.locos.values()))):
            return self.rend(409, {"erreur": "des trains roulent"})
        op = self.path.rsplit("/", 1)[1]
        if not reseaux.lance(op, n if op in ("relie", "oublie", "change") else None, m if op in ("relie", "change") else None, centrale.cible[0] if centrale else z21.USINE):
            return self.rend(409, {"erreur": "occupé"})
        self.rend(200, {"ok": True})

    def console(self, op):
        """Réservé aux admins : ouvrir la console, y taper, donner sa taille, la fermer. Le mot de passe du Raspberry est demandé dedans, par le système."""
        d = self.objet(200_000)
        if d is None:
            return
        with verrou:
            c = self.moi()
        if not self.admin(c):
            return self.rend(403, {"erreur": "réservé aux admins"})
        i, l, k = c["id"], d.get("l"), d.get("c")
        if op == "ferme":
            terminal.ferme(i)
            return self.rend(200, {"ok": True})
        if op == "tape":
            t = d.get("t")
            if not isinstance(t, str) or not 0 < len(t) <= 50_000:
                return self.rend(400, {"erreur": "contenu invalide"})
            return self.rend(200, {"ok": True}) if terminal.tape(i, t) else self.rend(410, {"erreur": "console fermée"})
        if type(l) is not int or type(k) is not int or not 5 <= l <= 200 or not 20 <= k <= 400:
            return self.rend(400, {"erreur": "contenu invalide"})
        if op == "taille":
            return self.rend(200, {"ok": terminal.taille(i, l, k)})
        r = terminal.ouvre(i, c.get("n", ""), l, k)
        self.rend({"ok": 200, "prise": 409}.get(r, 502), {"ok": True} if r == "ok" else {"erreur": r, "qui": terminal.nom if r == "prise" else ""})

    def raspberry(self, op):
        """Réservé aux admins : éteindre ou redémarrer le Raspberry."""
        if self.objet() is None:
            return
        with verrou:
            c = self.moi()
        if not self.admin(c):
            return self.rend(403, {"erreur": "réservé aux admins"})
        # centrale perdue : redémarrer peut être le remède, on ne le refuse pas
        if centrale and centrale.ok() and (centrale.cvi or any(l.get("v") for l in list(centrale.locos.values()))):
            return self.rend(409, {"erreur": "des trains roulent"})
        if versions.occupe in ("installe", "revient"):
            return self.rend(423, {"erreur": "occupé"})
        r = reseaux.demande({"op": op}, 30).get("r")
        if r != "ok":
            return self.rend(423 if r == "occupe" else 502, {"erreur": r})
        cahier.note("app", f"Raspberry {'éteint' if op == 'eteint' else 'redémarré'}, par {c.get('n', '')}")
        cahier.ecris()
        self.rend(200, {"ok": True})

    def paquet(self, n):
        """Un fichier de mise à jour choisi sur un téléphone, pour un Raspberry sans Internet."""
        with verrou:
            ok = self.admin(self.moi())
        if not ok or not 0 < n <= maj.MAXI or self.headers.get("X-Poste") != "1" or not place(n):
            self.close_connection = True  # refusé sans lire la suite
            return self.rend(403 if not ok else 413, {"erreur": "refusé"})
        d = self.rfile.read(n)
        if self.permis():
            self.maj("installe", d)

    def maj(self, op, octets=None):
        """Réservé aux admins : chercher une version, l'installer, ou revenir à celle d'avant."""
        with verrou:
            if not self.admin(self.moi()):
                return self.rend(403, {"erreur": "réservé aux admins"})
        # Lokab va redémarrer : aucun train ne doit rouler
        if op != "cherche" and centrale and (centrale.cvi or any(l.get("v") for l in list(centrale.locos.values()))):
            return self.rend(409, {"erreur": "des trains roulent"})
        if not versions.lance(op, octets):
            return self.rend(423, {"erreur": "occupé"})
        self.rend(200, {"ok": True})

    def reglage(self, corps):
        """Réservé aux admins : chercher la centrale, son adresse, et les CV de la loco posée seule sur la voie."""
        global centrale
        with verrou:
            if not self.admin(self.moi()):
                return self.rend(403, {"erreur": "réservé aux admins"})
        try:
            d = json.loads(corps)
            if not isinstance(d, dict):
                raise ValueError
            if self.path == "/api/z21/cherche":
                if centrale and centrale.cvi:
                    return self.rend(409, {"erreur": "réglage en cours"})
                return self.rend(200, {"l": z21.cherche([z21.USINE, *([centrale.cible[0]] if centrale else []), *reseau.voisins()])})
            if self.path == "/api/z21/adresse":
                if centrale and any(l.get("v") for l in list(centrale.locos.values())):
                    return self.rend(409, {"erreur": "des trains roulent"})
                z21.range_adresse(DONNEES, str(d.get("h")), d.get("p"))
                vieille, centrale = centrale, z21.depuis(DONNEES, cahier)
                if vieille:
                    vieille.ferme()
                return self.rend(200, {"actif": True, **centrale.resume()})
            if centrale is None:
                return self.rend(404, {"erreur": "pas de centrale"})
            i, n, v = str(d.get("i")), d.get("n"), d.get("v")
            if not re.match(r"^\w{4,40}$", i):
                raise ValueError
            if d.get("op") == "fin":
                centrale.fin_cv(i)
                return self.rend(200, {"r": "ok"})
            if type(n) is not int or not 1 <= n <= 1024 or d.get("op") not in ("lire", "ecrire"):
                raise ValueError
            if d["op"] == "lire":
                v = None
            elif type(v) is not int or not 0 <= v <= 255 or n in z21.CV_FIXE:
                raise ValueError
        except (ValueError, TypeError):
            return self.rend(400, {"erreur": "contenu invalide"})
        r = centrale.cv(i, n, v)
        self.rend(200, {"r": r[0], "v": r[1]})

    def nom_photo(self):
        """Nom demandé, si la demande vient d'un admin et si le nom reste dans le dossier."""
        if not self.permis():
            return None
        n = unicodedata.normalize("NFC", unquote(self.path[len("/api/photos/"):])).strip()
        if self.headers.get("X-Poste") != "1" or not 0 < len(n.encode()) <= 200 or n[0] == "." \
                or re.search(r"[/\\\x00-\x1f\x7f]", n):
            self.rend(400, {"erreur": "demande invalide"})
            return None
        with verrou:
            ok = self.admin(self.moi())
        if not ok:
            self.rend(403, {"erreur": "réservé à un admin"})
            return None
        return n

    def do_PUT(self):
        try:
            n = int(self.headers.get("Content-Length", 0))
        except ValueError:
            n = 0
        if self.path == "/api/maj/paquet":
            return self.paquet(n)
        if not self.path.startswith("/api/photos/") or n <= 0:
            return self.rend(400, {"erreur": "demande invalide"})
        if n > MAX:
            return self.rend(413, {"erreur": "trop gros"})
        d = self.rfile.read(n)
        nom = self.nom_photo()
        if nom is None:
            return
        ext = sorte(d)
        if ext is None or len(d) != n:
            return self.rend(400, {"erreur": "ce n'est pas une image"})
        if not place(n):
            return self.rend(507, {"erreur": "carte SD pleine"})
        with verrou:
            if nom.casefold() in {os.path.splitext(f)[0].casefold() for f in photos()}:
                return self.rend(409, {"erreur": "nom déjà pris"})
            os.makedirs(LOCOS, exist_ok=True)
            tmp = os.path.join(LOCOS, ".envoi.tmp")
            with open(tmp, "wb") as f:
                f.write(d)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, os.path.join(LOCOS, nom + ext))
        self.rend(200, {"f": nom + ext})

    def do_PATCH(self):
        if self.path == "/api/parc":
            return self.parc()
        i = self.cible()
        if i is None:
            return
        d = self.objet(MAX)
        if d is None:
            return
        with verrou:
            m, c = self.moi(), compte(i)
            if c is None:
                return self.rend(410, {"erreur": "compte supprimé"})
            if d == {"dem": True}:  # code oublié : la demande vient forcément de quelqu'un qui n'est pas entré
                if c.get("ad") or not acces.a_code(c):
                    return self.rend(409, {"erreur": "sans objet"})
                c["dem"] = True
            elif set(d) == {"ad"} and type(d["ad"]) is bool:
                if not self.admin(m):
                    return self.rend(403, {"erreur": "réservé aux admins"})
                if d["ad"] and not acces.a_code(c):
                    return self.rend(409, {"erreur": "il faut un code"})
                if not d["ad"] and not [x for x in admins() if x is not c]:
                    return self.rend(409, {"erreur": "dernier admin"})
                c["ad"] = d["ad"]
                if not d["ad"]:
                    terminal.ferme(i)
            else:
                if c is not m:
                    return self.rend(403, {"erreur": "ce compte n'est pas à toi"})
                n = d.get("n", c["n"])
                if not all(CHAMPS.match(k) for k in d) or not isinstance(n, str) or not 0 < len(n.strip()) <= 20:
                    return self.rend(400, {"erreur": "contenu invalide"})
                if not nom_libre(n.strip(), i):
                    return self.rend(409, {"erreur": "nom déjà pris"})
                cfg = {**(c.get("cfg") or {}), **{k[4:]: v for k, v in d.items() if k.startswith("cfg.")}}
                if len(json.dumps(cfg, ensure_ascii=False).encode()) > MAX_CFG or not place(MAX_CFG):
                    return self.rend(413, {"erreur": "trop gros"})
                for k, v in d.items():
                    if k.startswith("cfg."):
                        c.setdefault("cfg", {})[k[4:]] = v
                    else:
                        c[k] = n.strip() if k == "n" else v
            c["vuT"] = max(c.get("vuT", 0), presence.get(i, (0,))[0])
            ecrire(comptes)
        self.rend(200, {"ok": True})

    def do_DELETE(self):
        if self.path.startswith("/api/photos/"):
            nom = self.nom_photo()
            if nom is None:
                return
            with verrou:
                if nom not in photos():
                    return self.rend(404, {"erreur": "photo inconnue"})
                if os.path.splitext(nom)[0] in {l["f"].get("img") for l in locos.p["L"]}:
                    return self.rend(409, {"erreur": "une loco s'en sert"})
                os.remove(os.path.join(LOCOS, nom))
            return self.rend(200, {"ok": True})
        i = self.cible()
        if i is None:
            return
        with verrou:
            m = self.moi()
            if not self.admin(m) or m["id"] == i:
                return self.rend(403, {"erreur": "réservé aux admins"})
            comptes[:] = [c for c in comptes if c["id"] != i]
            sessions.chasse(i)
            terminal.ferme(i)
            presence.pop(i, None)
            ecrire(comptes)
        self.rend(200, {"ok": True})


if __name__ == "__main__":
    print(f"http://localhost:{PORT}  données : {DONNEES}", flush=True)
    os.umask(0o077)
    reseau.serre(DONNEES)
    prepare()
    if PORT_TLS:
        try:
            cert = reseau.certificat(DONNEES)
            cadenas = cert and reseau.Chiffre((ADRESSE, PORT_TLS), Serveur, cert)
        except (OSError, ValueError) as e:  # sans cadenas, Lokab marche quand même
            print("pas de cadenas :", e, flush=True)
        if cadenas:
            threading.Thread(target=cadenas.serve_forever, daemon=True).start()
    journal.copie(cahier)
    cahier.note("app", f"Lokab {maj.VERSION} démarre")
    centrale = z21.depuis(DONNEES, cahier)
    wifi.Gardien(reseaux, lambda: centrale, cahier, journal.sante).start()

    def fin(*_):
        if centrale:
            centrale.ferme()  # les trains menés depuis l'app s'arrêtent avec elle
        cahier.note("app", "Lokab s’arrête")
        cahier.ecris()
        os._exit(0)
    signal.signal(signal.SIGTERM, fin)
    signal.signal(signal.SIGINT, fin)
    ThreadingHTTPServer((ADRESSE, PORT), Serveur).serve_forever()
