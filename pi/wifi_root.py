#!/usr/bin/python3 -I
"""Le seul programme de Lokab qui touche au Wi-Fi du Raspberry, l'éteint et ouvre sa console. systemd le lance en root pour une demande, reçue par /run/lokab-wifi.sock.

Demandes, une ligne JSON : etat, cherche, relie (n = nom, m = mot de passe ou null si déjà enregistré, h = adresse de la centrale), mdp (n),
coupe (jusqu'à la prochaine demande ou au redémarrage), oublie (n : le mot de passe est effacé),
repare (niveau 1 à 3 : retrouve le Wi-Fi de la centrale quand il est perdu), traces (ce que le système a noté sur le Wi-Fi),
eteint, redemarre, console (une vraie session, où il faut le mot de passe du compte lokab du Raspberry),
borne (le Wi-Fi que le Raspberry émet, avec son mot de passe), change (n, m : son nouveau nom et son nouveau mot de passe).
La connexion que le Raspberry émet s'appelle toujours « Trains » dans NetworkManager, quel que soit le nom qu'on voit sur les appareils.
« Trains » et celui de la centrale partagent la même puce : même canal, et les deux se coupent pendant un changement.
Avant de toucher à quoi que ce soit, l'état d'avant est mis de côté ; en cas d'échec ou de coupure, il est remis."""
import base64
import fcntl
import ipaddress
import json
import os
import pty
import pwd
import re
import select
import signal
import socket
import struct
import subprocess
import sys
import termios
import time

C = "/etc/NetworkManager/system-connections"
Z, T = "Z21.nmconnection", "Trains.nmconnection"
E = "/var/lib/lokab-wifi"
WL, AP = "wlan0", "ap0"
CONNUS = 20
PRISE = "/run/lokab-console.sock"
QUI = "lokab"
LOGIN = ["/usr/bin/login", QUI]


def cmd(*a, delai=45):
    try:
        r = subprocess.run(a, capture_output=True, text=True, timeout=delai, env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C.UTF-8"})
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"


def nm(*a, delai=45):
    return cmd("nmcli", *a, delai=delai)


def lis(f):
    try:
        with open(f, "rb") as g:
            return g.read()
    except FileNotFoundError:
        return None


def pose(f, octets):
    """Écrit à côté puis remplace, lisible par root seulement."""
    if octets is None:
        if os.path.exists(f):
            os.remove(f)
        return
    tmp = os.path.join(os.path.dirname(f), "." + os.path.basename(f) + ".tmp")
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as g:
        g.write(octets)
        g.flush()
        os.fsync(g.fileno())
    os.replace(tmp, f)


def garde(nom, objet):
    pose(os.path.join(E, nom), json.dumps(objet, ensure_ascii=False).encode())


def lu(nom, vide):
    try:
        return json.loads(lis(os.path.join(E, nom)) or b"")
    except ValueError:
        return vide


def champs(ligne):
    """nmcli -t protège les « : » et les « \\ » des noms."""
    return [re.sub(r"\\(.)", r"\1", x) for x in re.findall(r"((?:[^:\\]|\\.)*)(?::|$)", ligne)]


def nom_ok(n):
    return isinstance(n, str) and 0 < len(n.encode()) <= 32 and n.isprintable()


def mdp_ok(m):
    return isinstance(m, str) and bool(re.fullmatch(r"[ -~]{8,63}|[0-9A-Fa-f]{64}", m))


def actif(nom):
    return any(champs(x)[:2] == [nom, "activated"] for x in nm("-t", "-f", "NAME,STATE", "con", "show", "--active", delai=10)[1].splitlines())


def nom_actuel():
    """Le nom du réseau enregistré : une suite d'octets ou un texte, selon qui a écrit le fichier."""
    if lis(os.path.join(C, Z)) is None:
        return ""
    return nm("-e", "no", "-g", "802-11-wireless.ssid", "con", "show", "Z21", delai=10)[1].rstrip("\n")


def borne():
    """Le Wi-Fi émis par le Raspberry : nom, canal, nombre d'appareils dessus."""
    n = nm("-e", "no", "-g", "802-11-wireless.ssid", "con", "show", "Trains", delai=10)[1].rstrip("\n")
    return {"n": n, "c": canal(AP), "a": cmd("iw", "dev", AP, "station", "dump", delai=10)[1].count("Station ")}


def connus():
    """Mots de passe déjà acceptés. Le premier vient du réseau relié avant l'arrivée de ce programme."""
    d = lu("connus.json", {})
    n = nom_actuel()
    if n and n not in d and actif("Z21"):
        d[n] = nm("-s", "-e", "no", "-g", "802-11-wireless-security.psk", "con", "show", "Z21", delai=10)[1].rstrip("\n")
        garde("connus.json", d)
    return d


def sorte(s):
    if "802.1X" in s or "WEP" in s:
        return "non"
    return "mdp" if "WPA1" in s or "WPA2" in s else "libre" if s.strip("- ") == "" else "non"


def autour():
    """Les réseaux 2,4 GHz, les seuls possibles à côté de « Trains »."""
    L, moi = {}, borne()["n"]
    for x in nm("-t", "-f", "SSID,CHAN,SIGNAL,SECURITY", "dev", "wifi", "list", "ifname", WL, "--rescan", "yes", delai=30)[1].splitlines():
        c = champs(x)
        if len(c) < 4 or not nom_ok(c[0]) or c[0] == moi or not re.fullmatch(r"\d{1,3}", c[1]) or not 1 <= int(c[1]) <= 13:
            continue
        s = int(c[2]) if c[2].isdigit() else 0
        if c[0] not in L or s > L[c[0]]["s"]:
            L[c[0]] = {"n": c[0], "s": s, "p": sorte(c[3])}
    return sorted(L.values(), key=lambda o: -o["s"])


def leve(nom, delai=35, essais=1):
    for i in range(essais):
        r = nm("-w", str(delai), "con", "up", nom, delai=delai + 8)
        if r[0] == 0:
            return r
        time.sleep(2 if i + 1 < essais else 0)
    return r


def cherche():
    """La puce trouve mal les autres réseaux tant qu'elle émet : si elle ne voit rien de neuf, « Trains » se coupe un instant."""
    L, n, coupe = autour(), nom_actuel(), False
    if not [o for o in L if o["n"] != n] and actif("Trains"):
        coupe = True
        garde("avant.json", {})
        try:
            nm("con", "down", "Trains", delai=15)
            for _ in range(4):
                time.sleep(2)
                L = autour() or L
                if [o for o in L if o["n"] != n]:
                    break
        finally:
            if leve("Trains", 20, 3)[0] == 0:
                pose(os.path.join(E, "avant.json"), None)
    d = connus()
    for o in L:
        o["k"] = o["n"] in d
    garde("vus.json", L)
    return {"r": "ok", "l": L, "coupe": coupe}


def canal(carte):
    m = re.search(r"channel (\d+) ", cmd("iw", "dev", carte, "info", delai=10)[1])
    return int(m[1]) if m else 0


def octets(n):
    return "".join(f"{b};" for b in n.encode())


def protege(m):
    return m.replace("\\", "\\\\").replace(" ", "\\s")


def fichier(n, m, h):
    """Le nom part en octets : aucun caractère ne peut ajouter une ligne ou un réglage."""
    a = ipaddress.IPv4Address(h)
    moi = ipaddress.IPv4Address((int(a) & ~255) + (250 if int(a) & 255 != 250 else 249))
    cle = protege(m) if m else ""
    secu = f"[wifi-security]\nkey-mgmt=wpa-psk\npsk={cle}\n\n" if m else ""
    return ("[connection]\nid=Z21\ntype=wifi\ninterface-name=" + WL + "\nautoconnect=true\nautoconnect-retries=0\n\n"
            "[wifi]\nmode=infrastructure\nssid=" + octets(n) + "\npowersave=2\n\n" + secu +
            f"[ipv4]\nmethod=manual\naddress1={moi}/32\nroute1={a}/32\nnever-default=true\nmay-fail=false\n\n[ipv6]\nmethod=disabled\n").encode()


def remet(av):
    """Remet les réseaux comme avant, « Trains » en dernier recours seul : c'est par lui qu'on commande Lokab."""
    if "t" in av:
        if "z" in av:
            nm("con", "down", "Z21", delai=15)
            pose(os.path.join(C, Z), base64.b64decode(av["z"]) if av["z"] else None)
        pose(os.path.join(C, T), base64.b64decode(av["t"]))
        nm("con", "reload", delai=15)
        time.sleep(1)
        if av.get("z"):
            leve("Z21", 20)
        nm("con", "down", "Trains", delai=15)
    if leve("Trains", 20, 3)[0] == 0:
        pose(os.path.join(E, "avant.json"), None)


def demarrage():
    return (lis("/proc/sys/kernel/random/boot_id") or b"?").decode().strip()


def lien():
    """La puce est-elle vraiment accrochée à un réseau ? NetworkManager peut le croire encore alors que c'est fini."""
    t = cmd("iw", "dev", WL, "link", delai=10)[1]
    m = re.search(r"signal: (-?\d+)", t)
    return "Connected to" in t, int(m[1]) if m else None


def repare(niveau):
    """Retrouve le Wi-Fi de la centrale. 1 : sans toucher à « Trains ». 2 : « Trains » se coupe, car la puce cherche mal pendant qu'elle émet,
    et suit la centrale si elle a changé de canal. 3 : la puce est aussi éteinte puis rallumée."""
    if niveau not in (1, 2, 3):
        return {"r": "invalide"}
    if not nom_actuel() or lu("coupe.json", "") == demarrage():
        return {"r": "rien"}  # pas de Wi-Fi choisi, ou coupé exprès
    t = lis(os.path.join(C, T))
    if niveau == 1 or t is None:
        autour()
        ok = leve("Z21", 20)[0] == 0
    else:
        garde("avant.json", {})
        ok = False
        try:
            nm("con", "down", "Trains", delai=15)
            if niveau == 3:
                nm("con", "down", "Z21", delai=15)
                for c, etat in ((AP, "down"), (WL, "down"), (WL, "up")):
                    cmd("ip", "link", "set", c, etat, delai=10)
                    time.sleep(1)
                time.sleep(2)
            for _ in range(3):
                autour()
                ok = leve("Z21", 20)[0] == 0
                if ok:
                    break
                time.sleep(2)
            c = canal(WL) if ok else 0
            if 1 <= c <= 13:
                neuf = re.sub(rb"(?m)^channel=.*$", b"channel=%d" % c, t)
                if neuf != t:
                    pose(os.path.join(C, T), neuf)
                    nm("con", "reload", delai=15)
                    time.sleep(1)
        finally:
            # « Trains » passe avant tout : sans lui, plus personne ne peut ouvrir Lokab
            if leve("Trains", 20, 3)[0]:
                nm("con", "down", "Z21", delai=15)
                leve("Trains", 20, 3)
            if actif("Trains"):
                pose(os.path.join(E, "avant.json"), None)
    l, s = lien()
    return {"r": "ok" if ok and l and actif("Z21") else "echec", "s": s, "c": canal(WL)}


def traces(minutes):
    """Les lignes du système sur le Wi-Fi. Les adresses des appareils sont presque toutes cachées : ce texte sera envoyé à quelqu'un."""
    if type(minutes) is not int or not 1 <= minutes <= 100_000:
        return {"r": "invalide"}
    t = cmd("journalctl", "-b", "--no-pager", "-o", "short-iso", "-n", "1500", "--since", f"-{minutes}min", "_SYSTEMD_UNIT=NetworkManager.service", "+",
            "_SYSTEMD_UNIT=wpa_supplicant.service", "+", "_TRANSPORT=kernel", delai=20)[1]
    t = re.sub(r"(?i)\b(?:[0-9a-f]{2}:){4}([0-9a-f]{2}:[0-9a-f]{2})\b", r"…\1", t)
    return {"r": "ok", "t": t[-120_000:]}


def relie(n, m, h):
    vus, d = {o["n"]: o for o in lu("vus.json", [])}, connus()
    if isinstance(n, str) and n in d:  # déjà relié une fois : pas besoin de l'avoir revu
        vus.setdefault(n, {"n": n, "p": "mdp" if d[n] else "libre"})
    a = ipaddress.IPv4Address(h)
    if not nom_ok(n) or n not in vus or vus[n]["p"] == "non" or not a.is_private or a.is_loopback or a in ipaddress.IPv4Network("10.42.0.0/24"):
        return {"r": "invalide"}
    if vus[n]["p"] == "libre":
        m = ""
    elif m is None:
        m = d.get(n)
    if vus[n]["p"] == "mdp" and not mdp_ok(m):
        return {"r": "mdp"}
    t = lis(os.path.join(C, T))
    if t is None or not re.search(rb"(?m)^interface-name=" + AP.encode() + rb"$", t):
        return {"r": "pasPret"}
    b = lambda x: base64.b64encode(x).decode() if x else ""
    av = {"z": b(lis(os.path.join(C, Z))), "t": b(t)}
    garde("avant.json", av)
    r = "echec"
    try:
        nm("con", "down", "Z21", delai=15)
        pose(os.path.join(C, Z), fichier(n, m, h))
        nm("con", "reload", delai=15)
        nm("con", "down", "Trains", delai=15)
        time.sleep(1)
        x = leve("Z21", 35)
        if x[0]:
            r = "mdp" if "ecret" in x[2] else "absent" if "could not be found" in x[2] else "echec"
        else:
            c = canal(WL)
            if 1 <= c <= 13:
                pose(os.path.join(C, T), re.sub(rb"(?m)^channel=.*$", b"channel=%d" % c, t))
                nm("con", "reload", delai=15)
                time.sleep(1)
                if leve("Trains", 20, 3)[0] == 0 and actif("Z21"):
                    r = "ok"
    finally:
        if r == "ok":
            pose(os.path.join(E, "avant.json"), None)
        else:
            remet(av)
    if r == "ok":
        pose(os.path.join(E, "coupe.json"), None)
        d.pop(n, None)
        d[n] = m
        garde("connus.json", dict(list(d.items())[-CONNUS:]))
    return {"r": r}


def change(n, m):
    """Nouveau nom et nouveau mot de passe du Wi-Fi émis. Tout le reste du fichier ne bouge pas."""
    t = lis(os.path.join(C, T))
    if not nom_ok(n) or n != n.strip() or n == nom_actuel():
        return {"r": "nom"}
    if not isinstance(m, str) or not re.fullmatch(r"[ -~]{8,63}", m) or m != m.strip():
        return {"r": "mdp"}
    if t is None or any(len(re.findall(rb"(?m)^" + k + rb"=", t)) != 1 for k in (b"ssid", b"psk")):
        return {"r": "pasPret"}
    av = {"t": base64.b64encode(t).decode()}
    garde("avant.json", av)
    r = "echec"
    try:
        x = re.sub(rb"(?m)^ssid=.*$", lambda _: b"ssid=" + octets(n).encode(), t)
        pose(os.path.join(C, T), re.sub(rb"(?m)^psk=.*$", lambda _: b"psk=" + protege(m).encode(), x))
        nm("con", "reload", delai=15)
        nm("con", "down", "Trains", delai=15)
        time.sleep(1)
        if leve("Trains", 20, 3)[0] == 0 and borne()["n"] == n:
            r = "ok"
    finally:
        if r == "ok":
            pose(os.path.join(E, "avant.json"), None)
        else:
            remet(av)
    return {"r": r}


def oublie(n):
    """Efface le mot de passe. Si c'est le réseau en cours, le Raspberry le quitte ; « Trains » reste."""
    d = connus()
    if n == nom_actuel() and n:
        nm("con", "down", "Z21", delai=15)
        pose(os.path.join(C, Z), None)
        nm("con", "reload", delai=15)
    elif n not in d:
        return {"r": "invalide"}
    d.pop(n, None)
    garde("connus.json", d)
    return {"r": "ok"}


def verrou(attend):
    """Une demande à la fois. Les petites se suivent, on ne patiente donc que quelques secondes."""
    v, fin = open(os.path.join(E, "verrou"), "w"), time.monotonic() + attend
    while True:
        try:
            fcntl.flock(v, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return v
        except BlockingIOError:
            if time.monotonic() > fin:
                return None
            time.sleep(.1)


def secours():
    """Après une coupure au mauvais moment : remet ce qui était en place."""
    av = lu("avant.json", None)
    if av is not None:
        remet(av)


# ---------- éteindre, redémarrer, console ----------

def arret(quoi):
    if os.path.exists("/var/lib/lokab-maj/en-cours"):
        return {"r": "occupe"}  # couper au milieu d'une mise à jour serait le pire moment
    return {"r": "echec" if cmd("systemctl", "--no-block", quoi, delai=15)[0] else "ok"}


def ouvre_console():
    """Ce programme-ci est enfermé (aucun droit en plus, système en lecture seule) : systemd lance la console à part, sinon sudo et apt ne marcheraient pas."""
    if cmd("systemctl", "is-active", "--quiet", "lokab-console", delai=10)[0] == 0:
        return {"r": "occupe"}
    if cmd("systemd-run", "--quiet", "--collect", "--unit=lokab-console", "--description=Lokab, console", "--property=TimeoutStopSec=5",
           "/usr/bin/python3", "-I", os.path.abspath(__file__), "console", delai=20)[0]:
        return {"r": "echec"}
    fin = time.monotonic() + 15
    while time.monotonic() < fin:
        if os.path.exists(PRISE):
            return {"r": "ok"}
        time.sleep(.1)
    return {"r": "echec"}


def appelant(s):
    return struct.unpack("3i", s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]


def console():
    """Une session « login » dans un vrai terminal, reliée au serveur de Lokab. C'est login, pas Lokab, qui vérifie le mot de passe.
    Du serveur : un octet (0 = touches, 1 = taille), deux octets de longueur, puis le contenu. Vers le serveur : ce que le terminal affiche."""
    qui = pwd.getpwnam(QUI)
    if os.path.exists(PRISE):
        os.remove(PRISE)
    if "sudo" not in cmd("id", "-nG", QUI)[1].split():
        cmd("usermod", "-aG", "sudo", QUI)
    porte = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        porte.bind(PRISE)  # umask 077 : root seul, jusqu'à la ligne suivante
        os.chown(PRISE, qui.pw_uid, qui.pw_gid)
        porte.listen(1)
        porte.settimeout(15)
        s, _ = porte.accept()
    except TimeoutError:
        return
    finally:
        porte.close()
        os.remove(PRISE)
    if appelant(s) != qui.pw_uid:
        return
    pid, t = pty.fork()
    if pid == 0:
        os.umask(0o022)
        os.execve(LOGIN[0], LOGIN, {"TERM": "linux", "LANG": "C.UTF-8", "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"})
    try:
        relaie(s, t, pid)
    finally:
        os.close(t)  # le terminal disparaît : ce qui tournait dedans s'arrête
        s.close()
        try:
            os.kill(pid, signal.SIGHUP)
        except ProcessLookupError:
            pass


def relaie(s, t, pid):
    recu, ecrit, fini = b"", b"", False
    while True:
        r, w, _ = select.select([s, t], [t] if ecrit else [], [], 1)
        if t in r:
            try:
                x = os.read(t, 65536)
            except OSError:  # login ferme puis rouvre son terminal : ce n'est la fin que s'il est parti
                x = b""
            if x:
                s.sendall(x)
            elif fini:
                return
            else:
                time.sleep(.05)
        elif fini:
            return
        if t in w:
            ecrit = ecrit[os.write(t, ecrit[:1024]):]
        if s in r:
            x = s.recv(65536)
            if not x:
                return
            recu += x
            while len(recu) >= 3 and len(recu) >= 3 + (n := recu[1] << 8 | recu[2]):
                if recu[0] == 1 and n == 4:
                    l, c = struct.unpack(">HH", recu[3:7])
                    if 5 <= l <= 200 and 20 <= c <= 400:
                        termios.tcsetwinsize(t, (l, c))
                elif recu[0] == 0:
                    ecrit += recu[3:3 + n]
                recu = recu[3 + n:]
        if not fini and os.waitpid(pid, os.WNOHANG)[0]:
            fini = True  # un dernier tour pour ce qui reste à afficher


def traite(d):
    op = d.get("op")
    if op == "etat":
        return {"r": "ok", "n": nom_actuel(), "relie": actif("Z21"), "k": list(connus()), "h": borne()}
    if op == "mdp":
        return {"r": "ok", "m": connus().get(d.get("n"))}
    if op == "cherche":
        return cherche()
    if op == "coupe":
        garde("coupe.json", demarrage())  # voulu : Lokab ne la relance pas tout seul avant le prochain démarrage
        nm("con", "down", "Z21", delai=15)
        return {"r": "echec" if actif("Z21") else "ok"}
    if op in ("eteint", "redemarre"):
        return arret({"eteint": "poweroff", "redemarre": "reboot"}[op])
    if op == "console":
        return ouvre_console()
    if op == "repare":
        return repare(d.get("niveau"))
    if op == "traces":
        return traces(d.get("minutes"))
    if op == "borne":
        return {"r": "ok", "m": nm("-s", "-e", "no", "-g", "802-11-wireless-security.psk", "con", "show", "Trains", delai=10)[1].rstrip("\n")}
    if op == "change":
        return change(d.get("n"), d.get("m"))
    if op == "oublie":
        return oublie(d.get("n"))
    if op == "relie":
        return relie(d.get("n"), d.get("m"), str(d.get("h")))
    return {"r": "invalide"}


def main():
    os.umask(0o077)
    if sys.argv[1:] == ["secours"]:
        v = verrou(0)
        return secours() if v else None
    if sys.argv[1:] == ["console"]:
        return console()
    v = verrou(6)
    try:
        d = json.loads(sys.stdin.buffer.readline(4000))
        if not isinstance(d, dict):
            raise ValueError
        if not v:
            r = {"r": "occupe"}
        else:
            secours()
            r = traite(d)
    except (ValueError, TypeError):
        r = {"r": "invalide"}
    sys.stdout.buffer.write(json.dumps(r, ensure_ascii=False).encode() + b"\n")
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
