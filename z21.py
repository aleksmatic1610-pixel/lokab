"""Liaison avec la Z21 (protocole LAN officiel, UDP 21105).

Le navigateur ne parle jamais à la Z21 : il dit au Raspberry ce qu'il veut, et le Raspberry décide.
Règles de sécurité, tenues ici et pas dans la page :
- un appareil qui ne donne plus de nouvelles voit ses trains s'arrêter ;
- un train n'a qu'un conducteur à la fois ;
- pendant un arrêt général ou une coupure, aucune vitesse ne passe ;
- quand le programme s'arrête, les trains qu'il menait s'arrêtent.
"""
import collections
import ipaddress
import os
import re
import select
import socket
import struct
import sys
import threading
import time

USINE = "192.168.0.111"  # l'adresse d'une Z21 qui sort de sa boîte
MODELES = {0x200: "Z21", 0x201: "Z21", 0x202: "SmartRail", 0x203: "z21", 0x204: "z21 start", 0x211: "Z21 XL", 0x215: "Z21 START newGen", 0x301: "Z21 pro LINK"}
MUET = 6.0        # secondes sans réponse de la Z21 avant de la dire perdue
DELAI = (2, 30)   # bornes du délai avant arrêt quand un appareil disparaît ; 0 = ses trains continuent


def trame(entete, donnees=b""):
    return struct.pack("<HH", 4 + len(donnees), entete) + donnees


def x(*o):
    c = 0
    for b in o:
        c ^= b
    return trame(0x40, bytes(o) + bytes([c]))


def adr(a):
    return ((a >> 8) | 0xC0 if a >= 128 else 0), a & 0xFF


def octet_vitesse(v, crans):
    """v de 0 à 126 (échelle de la page) vers l'octet DCC, sans le sens. -1 = arrêt immédiat."""
    if v < 0:
        return 1
    if v == 0:
        return 0
    n = max(1, min({14: 14, 28: 28, 128: 126}[crans], round(v / 126 * {14: 14, 28: 28, 128: 126}[crans])))
    if crans == 28:
        return (n + 3) >> 1 | ((n + 3) & 1) << 4
    return n + 1


def vitesse_octet(o, crans):
    o &= 0x7F
    if crans == 28:
        o &= 0x1F
        n = max(0, ((o & 0xF) << 1 | o >> 4) - 3)
        return round(n / 28 * 126)
    n = max(0, o - 1)
    return round(n / 14 * 126) if crans == 14 else min(126, n)


def conduire(a, v, avant, crans):
    return x(0xE4, 0x10 | {14: 0, 28: 2, 128: 3}[crans], *adr(a), octet_vitesse(v, crans) | (0x80 if avant else 0))


def fonction(a, n, on):
    return x(0xE4, 0xF8, *adr(a), (0x40 if on else 0) | n)


# CV7 et CV8 ne se modifient pas : écrire dans la CV8 remet beaucoup de décodeurs à zéro
CV_FIXE = {7, 8}


def lit_cv(n):
    return x(0x23, 0x11, (n - 1) >> 8, (n - 1) & 0xFF)


def ecrit_cv(n, v):
    return x(0x24, 0x12, (n - 1) >> 8, (n - 1) & 0xFF, v)


VOIE = {"ok": "Courant sur la voie", "arret": "Tous les trains sont arrêtés", "coupee": "La voie est sans courant", "court": "Court-circuit sur la voie",
        "prog": "La Z21 est en mode programmation"}
STOP, COURANT, COUPE = x(0x80), x(0x21, 0x81), x(0x21, 0x80)


class Z21:
    def __init__(self, hote, port=21105, journal=None):
        self.j = journal
        self.cible = (hote, port)
        self.v = threading.RLock()
        self.s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.s.settimeout(0.2)
        self.recu = 0.0           # dernière réponse de la Z21
        self.voie = None          # 'ok', 'arret', 'coupee', 'court', 'prog'
        self.mesures = {}
        self.locos = {}           # adresse : {v, av, f, crans, t}
        self.meneur = {}          # adresse : [appareil, nom, dernier ordre]
        self.app = {}             # appareil : {t, n, delai, seq}
        self.dus = {}             # arrêts donnés pendant que la Z21 était perdue : redonnés à son retour
        self.suivies = {}         # adresse : dernière demande de suivi
        self.fini = False
        self.trace = collections.deque(maxlen=60)  # derniers échanges, écrits si la Z21 se tait
        self.cvi = None           # appareil qui lit ou écrit des CV : pendant ce temps, rien ne roule
        self.cvt = 0.0
        self.cvrep = None
        self.cvoccupe = threading.Lock()
        self.compteur = int(time.time()) & 0xFFFFFF
        threading.Thread(target=self.ecoute, daemon=True).start()
        threading.Thread(target=self.veille, daemon=True).start()

    def dit(self, sorte, texte):
        if self.j:
            self.j.note(sorte, texte)

    # ---- réseau
    def envoie(self, *trames):
        for t in trames:
            self.trace.append((time.time(), ">", t))
            try:
                self.s.sendto(t, self.cible)
            except OSError:
                pass

    def ecoute(self):
        while not self.fini:
            try:
                p, de = self.s.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                time.sleep(0.2)
                continue
            if de[0] != self.cible[0]:
                continue
            with self.v:
                self.recu = time.time()
                self.trace.append((self.recu, "<", p))
                while len(p) >= 4:
                    n, h = struct.unpack_from("<HH", p)
                    if n < 4 or n > len(p):
                        break
                    self.lis(h, p[4:n])
                    p = p[n:]

    def lis(self, h, d):
        if h == 0x84 and len(d) >= 14:
            a, _, _, t, va, vv = struct.unpack("<hhhhHH", d[:12])
            self.mesures = {"ma": max(0, a), "temp": t, "alim": va, "tension": vv}
            self.etat(d[12])
        elif h == 0x40 and len(d) >= 3:
            if d[0] == 0x64 and d[1] == 0x14 and len(d) >= 6:
                self.cvrep = ("ok", (d[2] << 8 | d[3]) + 1, d[4])
            elif d[0] == 0x61 and d[1] in (0x12, 0x13):
                self.cvrep = ("court" if d[1] == 0x12 else "rien", None, None)
            elif d[0] == 0x61:
                self.voie = {0: "coupee", 1: "ok", 2: "prog", 8: "court"}.get(d[1], self.voie)
            elif d[0] == 0x81:
                self.voie = "arret"
            elif d[0] == 0x62 and d[1] == 0x22:
                self.etat(d[2])
            elif d[0] == 0xEF and len(d) >= 7:
                a = (d[1] & 0x3F) << 8 | d[2]
                cr = {0: 14, 2: 28, 4: 128}.get(d[3] & 7, 128)
                f = {0: bool(d[5] & 0x10), **{i + 1: bool(d[5] >> i & 1) for i in range(4)}}
                for k, o in enumerate(d[6:-1]):
                    f.update({5 + 8 * k + i: bool(o >> i & 1) for i in range(8) if 5 + 8 * k + i < 32})
                l = self.locos.setdefault(a, {})
                # juste après un ordre, la réponse à l'ordre d'avant peut encore arriver
                if time.time() - l.get("t", 0) > 0.6:
                    # une autre manette (app Roco, télécommande) a repris ce train
                    if a in self.meneur and "o" in l and (vitesse_octet(d[4], cr), d[4] & 0x80) != (vitesse_octet(l["o"], cr), l["o"] & 0x80):
                        self.meneur.pop(a)
                        self.dit("train", f"Loco {a} : reprise par une autre manette")
                    l.update(v=vitesse_octet(d[4], cr), av=bool(d[4] & 0x80), crans=cr)
                l["f"] = {**f, **{n: e for n, (e, t) in l.get("fo", {}).items() if time.time() - t < 0.6}}

    def etat(self, o):
        self.voie = "court" if o & 4 else "prog" if o & 0x20 else "coupee" if o & 2 else "arret" if o & 1 else "ok"

    def ok(self):
        return time.time() - self.recu < MUET

    def veille(self):
        """Une question par seconde à la Z21, et l'arrêt des trains dont l'appareil a disparu."""
        tour, avant, voie = 0, False, None
        while not self.fini:
            with self.v:
                t = time.time()
                if tour % 10 == 0:
                    ici = self.ok()
                    if not ici or not avant or tour % 300 == 0:
                        self.envoie(trame(0x50, struct.pack("<I", 0x10101)), x(0x21, 0x24))
                    if ici != avant:
                        print("Z21 OK" if ici else "Z21 silent, last frames:", flush=True)
                        L = [] if ici else [f"{q % 3600:.2f}{s}{o.hex()}" for q, s, o in self.trace]
                        for k in range(0, len(L), 6):
                            print("  ".join(L[k:k + 6]), flush=True)
                    if ici and not avant:
                        for a, l in list(self.dus.items()):
                            for _ in range(3):
                                self.envoie(conduire(a, 0, *l))
                            self.dit("train", f"Loco {a} : arrêt redonné au retour de la centrale")
                        self.dus.clear()
                    avant = ici
                    self.envoie(trame(0x85))
                    # la Z21 annonce les changements d'elle-même ; on relit une loco par seconde, par prudence
                    L = [a for a, q in self.suivies.items() if t - q < 5]
                    if L:
                        self.envoie(x(0xE3, 0xF0, *adr(L[tour // 10 % len(L)])))
                if self.voie != voie:
                    voie = self.voie
                    self.dit("liaison" if voie == "court" else "train", VOIE.get(voie, str(voie)))
                if self.cvi and t - self.cvt > 8 and not self.cvoccupe.locked():
                    self.fin_cv()  # l'appareil est parti sans rendre la voie
                for i, p in list(self.app.items()):
                    if t - p["t"] > (p["delai"] or DELAI[1]) and (p["delai"] or not self.mene(i)):
                        if p["nom"]:
                            self.dit("app", f"Appareil de {p['nom']} parti, sans nouvelles depuis {round(t - p['t'])} s")
                        self.oublie(i)
            tour += 1
            time.sleep(0.1)

    # ---- trains
    def ordre(self, a, v, av, crans):
        l = self.locos.setdefault(a, {"f": {}})
        l.update(v=max(0, v), av=av, crans=crans, t=time.time(), o=octet_vitesse(v, crans) | (0x80 if av else 0))
        self.envoie(conduire(a, v, av, crans))
        self.du(a, v, av, crans)

    def du(self, a, v, av, crans):
        """Un arrêt donné à une Z21 perdue part dans le vide, et le train roule encore : il faudra le redonner."""
        if v <= 0 and not self.ok():
            self.dus[a] = (av, crans)
        else:
            self.dus.pop(a, None)

    def mene(self, i):
        """Cet appareil a-t-il encore un train qui roule ?"""
        return any(m[0] == i and self.locos.get(a, {}).get("v") for a, m in self.meneur.items())

    def oublie(self, i):
        """Un appareil est parti : ses trains ralentissent avec la décélération de leur décodeur."""
        self.app.pop(i, None)
        for a, m in list(self.meneur.items()):
            if m[0] == i:
                l = self.locos.get(a, {})
                if l.get("v"):
                    for _ in range(3):  # UDP peut perdre une trame
                        self.ordre(a, 0, l.get("av", True), l.get("crans", 128))
                self.meneur.pop(a)

    def zero(self):
        """Pour que rien ne reparte tout seul quand le courant revient."""
        for a, l in self.locos.items():
            if l.get("v"):
                self.ordre(a, 0, l.get("av", True), l.get("crans", 128))
        self.meneur.clear()

    # ---- CV, sur la voie passée en mode programmation
    def question(self, t, n):
        """Une seule CV à la fois. Rend ('ok', valeur), ('rien',), ('court',) ou ('muet',)."""
        with self.v:
            self.cvrep = None
            self.envoie(t)
        debut = envoi = time.time()
        parole, prog, fin = 0, False, None
        while time.time() - debut < 13:
            time.sleep(0.02)
            with self.v:
                if self.cvi is None:
                    return ("arret", None)
                r = self.cvrep
                if r and (r[0] != "ok" or r[1] == n):
                    return (r[0], r[2])
                m = time.time()
                # la Z21 ne répond que si celui qui demande est aussi le dernier à lui avoir parlé :
                # avec l'app Roco ouverte à côté, il faut garder la parole pendant toute la lecture
                if m - parole > 0.15:
                    parole = m
                    self.envoie(trame(0x85))
                if self.voie == "prog":
                    prog, fin = True, None
                elif prog and fin is None:
                    fin = m
                # demande perdue en route, ou lecture finie sans réponse : on redemande
                if (not prog and m - envoi > 2) or (fin and m - fin > 0.5):
                    envoi, prog, fin = m, False, None
                    self.envoie(t)
        return ("muet", None)

    def cv(self, i, n, v=None):
        if not self.cvoccupe.acquire(blocking=False):
            return ("occupe", None)
        try:
            with self.v:
                if not self.ok():
                    return ("muet", None)
                if self.cvi not in (None, i):
                    return ("occupe", None)
                if self.cvi is None and any(l.get("v") for l in self.locos.values()):
                    return ("roule", None)
                if self.cvi is None and self.voie != "ok":
                    return ("arret", None)
                self.cvi, self.cvt = i, time.time()
            if v is not None:
                r = self.question(ecrit_cv(n, v), n)
                if r[0] != "ok":
                    return r
            r = self.question(lit_cv(n), n)  # après une écriture, on relit pour être sûr
            return ("different", r[1]) if v is not None and r[0] == "ok" and r[1] != v else r
        finally:
            self.cvt = time.time()
            self.cvoccupe.release()

    def fin_cv(self, i=None):
        with self.v:
            if self.cvi is None or i not in (None, self.cvi):
                return
            self.cvi = None
            self.meneur.clear()
            self.envoie(COURANT)

    def general(self, quoi):
        with self.v:
            if quoi != "marche":
                self.cvi = None
            if quoi == "stop":
                self.envoie(STOP, STOP)
                self.voie = "arret" if self.ok() else self.voie
                self.zero()
                self.envoie(STOP)
            elif quoi == "coupe":
                self.envoie(COUPE, COUPE)
                self.voie = "coupee" if self.ok() else self.voie
                self.zero()
                self.envoie(COUPE)
            else:
                if self.voie != "ok":
                    self.zero()
                self.envoie(COURANT)
        fin = time.time() + 0.6
        while quoi == "marche" and self.voie != "ok" and time.time() < fin:
            time.sleep(0.02)

    def actif(self, a):
        """Celui qui mène ce train, s'il roule ou s'il vient de recevoir un ordre."""
        m = self.meneur.get(a)
        if m and (self.locos.get(a, {}).get("v") or time.time() - m[2] < 2):
            return m
        return None

    def echange(self, i, nom, d):
        """Un appareil donne ses ordres et reçoit l'état de ses locos. Lève ValueError si c'est mal écrit."""
        ordres, suivi = d.get("l", []), d.get("s", [])
        entier = lambda q, a, b: type(q) is int and a <= q <= b
        if not (isinstance(ordres, list) and isinstance(suivi, list) and len(ordres) <= 60 and len(suivi) <= 200
                and entier(d.get("n"), 0, 1 << 40) and entier(d.get("q"), 0, 1 << 50) and re.match(r"^\w{4,40}$", i)
                and all(entier(a, 1, 10239) for a in suivi)):
            raise ValueError
        for o in ordres:
            if not (isinstance(o, dict) and entier(o.get("a"), 1, 10239) and ("v" not in o or entier(o["v"], -1, 126))
                    and type(o.get("av", True)) is bool and o.get("cr", 128) in (14, 28, 128) and isinstance(o.get("f", []), list)
                    and all(isinstance(f, list) and len(f) == 2 and entier(f[0], 0, 31) and type(f[1]) is bool for f in o.get("f", []))):
                raise ValueError
        with self.v:
            t, neuf, refus = time.time(), False, []
            p = self.app.get(i)
            if p is None or p["n"] != d["n"]:
                # appareil inconnu ou revenu après son arrêt : ses anciens ordres ne valent plus rien
                if p is None:
                    self.compteur += 1
                    p = self.app[i] = {"n": self.compteur, "seq": {}, "nom": ""}
                neuf, ordres = True, []
            p["t"] = t
            if nom and nom != p["nom"]:
                p["nom"] = nom
                self.dit("app", f"Appareil de {nom} relié")
            if type(d.get("p")) is int and 0 < d["p"] < 100_000:
                self.dit("app", f"Appareil de {nom} : Lokab perdu pendant {d['p']} s")
            q = d["delai"] if type(d.get("delai")) in (int, float) else 4
            p["delai"] = 0 if q == 0 else max(DELAI[0], min(DELAI[1], q))
            for a in suivi:
                if t - self.suivies.get(a, 0) > 5:
                    self.envoie(x(0xE3, 0xF0, *adr(a)))
                self.suivies[a] = t
            for o in ordres:
                a, v = o["a"], o.get("v")
                if d["q"] <= p["seq"].get(a, -1):
                    continue  # un ordre plus récent est déjà passé
                m = self.actif(a)
                l = self.locos.get(a, {})
                arret = v is not None and v <= 0
                # arrêter est toujours permis ; le reste seulement à celui qui mène
                if m and m[0] != i and not o.get("prend") and not arret:
                    refus.append(a)
                    continue
                q = l.get("stop")  # quelqu'un d'autre vient d'appuyer sur STOP
                if v and v > 0 and q and q[0] != i and t - q[1] < 2:
                    refus.append(a)
                    continue
                if self.cvi:
                    refus.append(a)
                    continue
                if not self.ok() or (v and v > 0 and self.voie != "ok"):
                    refus.append(a)
                    if not arret:
                        continue
                p["seq"][a] = d["q"]
                if m and m[0] != i and not o.get("prend"):
                    self.meneur.pop(a)
                    l["stop"] = (i, t)
                elif (v and v > 0) or (m and m[0] == i) or o.get("prend"):  # arrêter un train ne donne pas sa conduite
                    self.meneur[a] = [i, nom, t]
                if v is not None:
                    self.ordre(a, v, o.get("av", l.get("av", True)), o.get("cr", 128))
                    if self.j:
                        self.j.vitesse(a, v, o.get("av", l.get("av", True)), nom)
                    if v < 0:
                        self.envoie(conduire(a, -1, o.get("av", l.get("av", True)), o.get("cr", 128)))
                for n, on in o.get("f", []):
                    q = self.locos.setdefault(a, {"f": {}})
                    q.setdefault("f", {})[n] = on
                    q.setdefault("fo", {})[n] = (on, t)
                    self.envoie(fonction(a, n, on))
                    self.dit("train", f"Loco {a} : fonction {n} {'allumée' if on else 'éteinte'}, par {nom}")
            L = {}
            for a in suivi:
                l, m = self.locos.get(a), self.actif(a)
                if l is None or "v" not in l:
                    continue
                L[a] = {"v": l["v"], "av": l["av"], "f": [n for n, e in l.get("f", {}).items() if e], "moi": bool(m and m[0] == i),
                        "par": m[1] if m and m[0] != i and l["v"] else "?" if l["v"] and not m else None}
            return {"n": p["n"], "neuf": neuf, "refus": refus, "l": L, **self.resume()}

    def resume(self):
        with self.v:
            return {"ok": self.ok(), "voie": self.voie, "cv": bool(self.cvi), "h": self.cible[0], "p": self.cible[1], **self.mesures}

    def ferme(self):
        with self.v:
            for i in list(self.app):
                self.oublie(i)
            self.fin_cv()
            self.fini = True
            self.envoie(trame(0x30))


def cherche(adresses, port=21105, duree=2.5):
    """Demande à chaque adresse si une centrale y répond. Que des questions : rien ne change sur la voie."""
    T, cibles = {}, list(dict.fromkeys(adresses))
    # Linux retient 3 s chaque question vers une adresse vide : une seule prise se boucherait
    prises = [socket.socket(socket.AF_INET, socket.SOCK_DGRAM) for _ in range(0, len(cibles), 32)]
    de = {h: prises[i // 32] for i, h in enumerate(cibles)}

    def demande(h, *questions):
        for q in questions:
            try:
                de[h].sendto(q, (h, port))
            except OSError:
                pass

    def ecoute(temps):
        fin = time.monotonic() + temps
        while (reste := fin - time.monotonic()) > 0:
            for s in select.select(prises, [], [], reste)[0]:
                try:
                    p, (h, q) = s.recvfrom(2048)
                except OSError:  # une adresse sans personne
                    continue
                if q != port or de.get(h) is not s:
                    continue
                while len(p) >= 4:
                    n, e = struct.unpack_from("<HH", p)
                    if n < 4 or n > len(p):
                        break
                    if e in (0x10, 0x1A, 0x40):
                        o = T.setdefault(h, {"h": h, "m": ""})
                        if e == 0x1A and n >= 12:
                            o["m"] = MODELES.get(struct.unpack_from("<I", p, 4)[0], "")
                    p = p[n:]

    try:
        for s in prises:
            s.setblocking(False)
        for _ in range(2):  # UDP peut perdre une question
            for i, h in enumerate(cibles):
                demande(h, trame(0x10), trame(0x1A), x(0x21, 0x24))
                if i % 16 == 15:
                    ecoute(0.02)
            ecoute(duree / 2)
        for h in T:
            demande(h, trame(0x30))  # au revoir
    finally:
        for s in prises:
            s.close()
    return list(T.values())


def range_adresse(dossier, h, p):
    """Garde l'adresse choisie dans la page Connexion. Lève ValueError si elle n'est pas sur le réseau de la maison."""
    a = ipaddress.IPv4Address(h)
    if not (a.is_private or a.is_link_local) or a.is_unspecified or type(p) is not int or not 0 < p < 65536:
        raise ValueError
    f = os.path.join(dossier, "z21.txt")
    os.makedirs(dossier, exist_ok=True)
    with open(f + ".tmp", "w", encoding="utf-8") as g:
        g.write(f"{a}:{p}\n")
    os.replace(f + ".tmp", f)


def depuis(dossier, journal=None):
    """Adresse de la Z21 dans <données>/z21.txt ou POSTE_Z21. Sans adresse, la page dit que la centrale n'est pas reliée."""
    t = os.environ.get("POSTE_Z21", "")
    try:
        with open(os.path.join(dossier, "z21.txt"), encoding="utf-8") as f:
            t = f.read()
    except FileNotFoundError:
        pass
    m = re.match(r"^\s*(\d{1,3}(?:\.\d{1,3}){3})(?::(\d{1,5}))?\s*$", t)
    return Z21(m[1], int(m[2] or 21105), journal) if m else None


if __name__ == "__main__":  # z21.py [adresse] : une centrale répond-elle ?
    L = cherche(sys.argv[1:] or [USINE])
    print("\n".join(f"Centrale trouvée : {o['h']} {o['m']}" for o in L) or "Pas de réponse")
    sys.exit(not L)
