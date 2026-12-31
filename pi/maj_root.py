#!/usr/bin/python3 -I
"""Installe une nouvelle version de Lokab. systemd le lance en root pour une demande, reçue par /run/lokab-maj.sock.

Demandes, une ligne JSON : etat, installe (le paquet déposé par le serveur), revient (la version d'avant).
Un paquet : ENTETE, 64 octets de signature Ed25519, puis un zip de l'app. Sans signature valable, rien n'est ouvert.
Dans /home/lokab, tout est lu et écrit par un second programme sans droits : root n'y suit jamais un lien piégé.
La version d'avant est mise de côté ; si la nouvelle ne répond pas, ou si le courant est coupé, elle est remise."""
import ctypes
import fcntl
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

ENTETE = b"LOKABMAJ1\n"
MAISON = "/home/lokab"
PAQUET = MAISON + "/donnees/maj/paquet"
ICI = "/usr/local/lib/lokab"
E = "/var/lib/lokab-maj"
SITE = "http://127.0.0.1"
OPENSSL = "/usr/bin/openssl"
RACINE = {"wifi_root.py": "wifi.py", "maj_root.py": "maj.py"}  # les deux programmes root se mettent à jour avec l'app
NOM = re.compile(r"(?:[a-z0-9_-]+\.(?:py|sh|txt|json|pem)|maquette/index\.html|maquette/polices/[a-z0-9.-]+)\Z")
OBLIGES = {"version.txt", "serveur.py", "maquette/index.html"}
MAXI, MAXI_OUVERT = 30_000_000, 60_000_000


class Refus(Exception):
    pass


def numero(v):
    if not re.fullmatch(r"\d{1,4}\.\d{1,4}\.\d{1,4}", v or ""):
        raise Refus("illisible")
    return tuple(map(int, v.split(".")))


def pose(f, octets, droits=0o600):
    """Écrit à côté puis remplace : une coupure ne laisse jamais un fichier à moitié écrit."""
    tmp = f + ".tmp"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, droits), "wb") as g:
        g.write(octets)
        g.flush()
        os.fsync(g.fileno())
    os.chmod(tmp, droits)
    os.replace(tmp, f)


def lis(f):
    try:
        with open(f, "rb") as g:
            return g.read()
    except FileNotFoundError:
        return None


def ote(f):
    try:
        os.remove(f)
    except FileNotFoundError:
        pass


# ---------- sans droits, dans /home/lokab ----------

def sort():
    """L'app en place, dans un zip."""
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for ou, D, F in os.walk(MAISON + "/app"):
            for n in F:
                f = os.path.join(ou, n)
                r = os.path.relpath(f, MAISON + "/app")
                if NOM.match(r) and stat.S_ISREG(os.lstat(f).st_mode):
                    z.write(f, r)
    return b.getvalue()


def echange(a, b):
    """Échange deux dossiers d'un seul coup : à aucun moment l'app n'est absente."""
    c = ctypes.CDLL(None, use_errno=True)
    if c.renameat2(-100, a.encode(), -100, b.encode(), 2):
        raise OSError(ctypes.get_errno(), "échange impossible")


def met(octets):
    neuf, app = MAISON + "/app.neuf", MAISON + "/app"
    shutil.rmtree(neuf, ignore_errors=True)
    os.mkdir(neuf, 0o755)
    with zipfile.ZipFile(io.BytesIO(octets)) as z:
        for i in z.infolist():
            f = os.path.join(neuf, i.filename)
            os.makedirs(os.path.dirname(f), 0o755, exist_ok=True)
            pose(f, z.read(i), 0o644)
    os.sync()
    echange(neuf, app)
    os.sync()
    shutil.rmtree(neuf, ignore_errors=True)


def enfant(quoi, entree=b""):
    r = subprocess.run(["/usr/bin/python3", "-I", os.path.abspath(__file__), quoi], input=entree, stdout=subprocess.PIPE, timeout=90,
                       user="lokab", group="lokab", extra_groups=[], cwd="/", env={"PATH": "/usr/bin:/bin"})
    if r.returncode:
        raise OSError("échec : " + quoi)
    return r.stdout


# ---------- en root ----------

def signe(corps, signature):
    with tempfile.TemporaryDirectory() as d:
        pose(d + "/c", corps)
        pose(d + "/s", signature)
        return subprocess.run([OPENSSL, "pkeyutl", "-verify", "-pubin", "-inkey", ICI + "/cle-publique.pem", "-rawin", "-in", d + "/c", "-sigfile", d + "/s"],
                              capture_output=True, timeout=30).returncode == 0


def ouvre(paquet):
    """Rend (version, zip) d'un paquet signé."""
    n = len(ENTETE)
    if not paquet or paquet[:n] != ENTETE or len(paquet) < n + 100:
        raise Refus("illisible")
    corps = paquet[n + 64:]
    if not signe(ENTETE + corps, paquet[n:n + 64]):
        raise Refus("signature")
    try:
        with zipfile.ZipFile(io.BytesIO(corps)) as z:
            L = z.infolist()
            noms = [i.filename for i in L]
            if len(set(noms)) != len(noms) or not OBLIGES <= set(noms) or not all(NOM.match(x) for x in noms) or sum(i.file_size for i in L) > MAXI_OUVERT or z.testzip():
                raise Refus("illisible")
            return z.read("version.txt").decode().strip(), corps
    except (zipfile.BadZipFile, UnicodeDecodeError):
        raise Refus("illisible") from None


def paquet():
    try:
        with open(os.open(PAQUET, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as g:
            s = os.fstat(g.fileno())
            if not stat.S_ISREG(s.st_mode) or s.st_size > MAXI:
                raise Refus("illisible")
            return g.read(MAXI + 1)
    except OSError:
        raise Refus("illisible") from None


def version_de(octets):
    with zipfile.ZipFile(io.BytesIO(octets)) as z:
        try:
            return z.read("version.txt").decode().strip()
        except KeyError:
            return "0.0.0"


def racine(octets):
    """Les programmes root de ce zip."""
    with zipfile.ZipFile(io.BytesIO(octets)) as z:
        return {RACINE[n]: z.read(n) for n in z.namelist() if n in RACINE}


def relance():
    subprocess.run(["/usr/bin/systemctl", "restart", "lokab"], capture_output=True, timeout=60)


def repond(v, delai=45):
    """La nouvelle version répond-elle, page comprise ?"""
    fin = time.monotonic() + delai
    while time.monotonic() < fin:
        try:
            with urllib.request.urlopen(SITE + "/api/version", timeout=4) as r:
                ok = json.loads(r.read(1000)).get("v") == v
            if ok:
                with urllib.request.urlopen(SITE + "/", timeout=8) as r:
                    if r.status == 200 and b"</html>" in r.read()[-200:]:
                        return True
        except (OSError, ValueError, AttributeError):
            pass
        time.sleep(1)
    return False


def fini(r, v):
    pose(E + "/fin.json", json.dumps({"r": r, "v": v, "t": int(time.time())}).encode())


def met_racine(d):
    for n, o in d.items():
        pose(os.path.join(ICI, n), o, 0o755)


def remet():
    """Reprend la version d'avant l'essai en cours."""
    a = lis(E + "/essai.zip")
    v = (lis(E + "/en-cours") or b"").decode()
    if a:
        met_racine({n: o for n in RACINE.values() if (o := lis(E + "/essai-" + n))})
        enfant("met", a)
        relance()
        repond(version_de(a))
    fini("remis", v)
    ote(E + "/en-cours")


def installe(v, octets, programmes):
    actuel = enfant("sort")
    pose(E + "/essai.zip", actuel)
    for n in RACINE.values():
        if o := lis(os.path.join(ICI, n)):
            pose(E + "/essai-" + n, o)
    pose(E + "/en-cours", v.encode())
    os.sync()
    try:
        enfant("met", octets)
        met_racine(programmes)
        relance()
        bon = repond(v)
    except (OSError, subprocess.SubprocessError, zipfile.BadZipFile) as e:
        print("mise à jour :", e, file=sys.stderr)
        bon = False
    if not bon:
        return remet()
    # la version quittée devient celle où l'on peut revenir
    os.replace(E + "/essai.zip", E + "/avant.zip")
    for n in RACINE.values():
        if os.path.exists(E + "/essai-" + n):
            os.replace(E + "/essai-" + n, E + "/avant-" + n)
    fini("ok", v)
    ote(E + "/en-cours")


def verrou(delai):
    v = open(E + "/verrou", "w")
    fin = time.monotonic() + delai
    while True:
        try:
            fcntl.flock(v, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return v
        except BlockingIOError:
            if time.monotonic() > fin:
                return None
            time.sleep(.1)


def secours():
    """Après une coupure en pleine installation : la nouvelle version marche, ou l'ancienne revient."""
    v = (lis(E + "/en-cours") or b"").decode()
    if v:
        if repond(v):
            fini("ok", v)
            ote(E + "/en-cours")
        else:
            remet()


def etat():
    a = lis(E + "/avant.zip")
    f = lis(E + "/fin.json")
    return {"r": "ok", "avant": version_de(a) if a else None, "fin": json.loads(f) if f else None}


def reponse(o):
    try:
        sys.stdout.buffer.write(json.dumps(o, ensure_ascii=False).encode() + b"\n")
        sys.stdout.buffer.flush()
    except OSError:
        pass


def main():
    if sys.argv[1:] == ["sort"]:
        return sys.stdout.buffer.write(sort())
    if sys.argv[1:] == ["met"]:
        os.umask(0o022)
        return met(sys.stdin.buffer.read())
    os.umask(0o077)
    if sys.argv[1:] == ["secours"]:
        v = verrou(5)
        return secours() if v else None
    try:
        d = json.loads(sys.stdin.buffer.readline(2000))
        op = d.get("op")
        if op == "etat":
            return reponse(etat())
        if op not in ("installe", "revient"):
            raise Refus("invalide")
        v = verrou(1)
        if not v:
            raise Refus("occupe")
        if op == "installe":
            n, octets = ouvre(paquet())
            if numero(n) <= numero(version_de(enfant("sort"))):
                raise Refus("vieille")
        else:
            octets = lis(E + "/avant.zip")
            if not octets:
                raise Refus("vieille")
            n = version_de(octets)
        # au retour, les programmes root sont ceux que root a gardés, jamais ceux de /home
        programmes = racine(octets) if op == "installe" else {x: o for x in RACINE.values() if (o := lis(E + "/avant-" + x))}
        reponse({"r": "ok", "v": n})
        # Lokab va s'arrêter : le résultat se lira ensuite avec « etat »
        installe(n, octets, programmes)
    except Refus as e:
        reponse({"r": e.args[0]})
    except (ValueError, TypeError, AttributeError):
        reponse({"r": "invalide"})
    except (OSError, subprocess.SubprocessError) as e:
        print("mise à jour :", e, file=sys.stderr)
        reponse({"r": "echec"})


if __name__ == "__main__":
    main()
