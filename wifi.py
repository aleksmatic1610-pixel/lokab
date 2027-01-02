"""Demandes de Wi-Fi de la page Connexion. Tout passe par le petit programme pi/wifi_root.py ; le serveur n'a lui-même aucun droit sur le Wi-Fi."""
import json
import os
import re
import socket
import subprocess
import threading
import time

CHEMIN = os.environ.get("POSTE_WIFI", "/run/lokab-wifi.sock")


class Wifi:
    def __init__(self):
        self.v = threading.Lock()
        self.occupe = ""   # cherche, relie, coupe, oublie ou change, pendant que ça dure
        self.fin = None    # résultat du dernier : {"op", "r", "n"}
        self.l = []        # réseaux vus à la dernière recherche
        self.quand = 0
        self.e, self.et = {}, -99

    def demande(self, d, delai):
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(delai)
                s.connect(CHEMIN)
                s.sendall(json.dumps(d).encode() + b"\n")
                b = b""
                while not b.endswith(b"\n") and len(b) < 400_000:
                    x = s.recv(65536)
                    if not x:
                        break
                    b += x
            r = json.loads(b)
            return r if isinstance(r, dict) else {"r": "echec"}
        except (OSError, ValueError):
            return {"r": "echec"}

    def etat(self, admin):
        with self.v:
            if not self.occupe and time.monotonic() - self.et > 4:
                self.e, self.et = self.demande({"op": "etat"}, 15), time.monotonic()
            r = {"dispo": os.path.exists(CHEMIN), "n": self.e.get("n", ""), "relie": bool(self.e.get("relie")), "occupe": self.occupe, "h": self.e.get("h")}
            if admin:
                r.update(k=self.e.get("k") or [], l=self.l, vieux=int(time.time() - self.quand) if self.quand else None, fin=self.fin)
            return r

    def mdp(self, n):
        """Sans nom : celui du Wi-Fi que le Raspberry émet."""
        return self.demande({"op": "mdp", "n": n} if n else {"op": "borne"}, 20).get("m")

    def lance(self, op, n=None, m=None, h=None):
        """Répond tout de suite : le Wi-Fi de l'appareil qui demande peut se couper en route. La page revient lire le résultat."""
        with self.v:
            if self.occupe:
                return False
            self.occupe, self.fin = op, None
        threading.Thread(target=self._fais, args=(op, n, m, h), daemon=True).start()
        return True

    def repare(self, niveau):
        """Retrouver le Wi-Fi de la centrale. None si une autre demande est en cours."""
        with self.v:
            if self.occupe:
                return None
            self.occupe = "repare"
        r = self.demande({"op": "repare", "niveau": niveau}, 230)
        with self.v:
            self.occupe, self.et = "", -99
        return r

    def traces(self, minutes):
        return self.demande({"op": "traces", "minutes": minutes}, 30).get("t") or ""

    def _fais(self, op, n, m, h):
        r = self.demande({"op": op, "n": n, "m": m, "h": h}, 250)
        with self.v:
            if op == "cherche" and r.get("r") == "ok":
                self.l, self.quand = r.get("l") or [], time.time()
            if op in ("relie", "oublie") and r.get("r") == "ok":
                for o in self.l:
                    if o["n"] == n:
                        o["k"] = op == "relie"
            self.occupe, self.et, self.fin = "", -99, {"op": op, "r": r.get("r", "echec"), "n": n}
        print(f"wifi : {op} {self.fin['r']}", flush=True)


def signal():
    """Force du Wi-Fi de la centrale en dBm (proche de 0 = fort), 0 s'il est perdu, None si on ne sait pas."""
    try:
        t = subprocess.run(["/usr/sbin/iw", "dev", "wlan0", "link"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"signal: (-?\d+)", t)
    return int(m[1]) if m else 0 if "Not connected" in t else None


class Gardien(threading.Thread):
    """Surveille la centrale. Quand elle se tait, il relance son Wi-Fi tout seul : doucement d'abord, puis en coupant « Trains » un instant.
    Centrale éteinte : il regarde toutes les 30 secondes, et ne coupe « Trains » que toutes les 10 minutes."""
    ESSAIS = ((0, 1), (4, 2), (10, 3))  # attente avant l'essai, niveau
    PETIT, FORT, DEPART = 30, 600, 25

    def __init__(self, reseaux, centrale, journal, sante):
        super().__init__(daemon=True)
        self.w, self.centrale, self.j, self.sante = reseaux, centrale, journal, sante
        self.panne = self.prochain = None
        self.bon = False  # le dernier essai a retrouvé le Wi-Fi
        self.k, self.fort, self.vu, self.mesure, self.faible = 0, 0, False, 0, False

    def run(self):
        self.debut = time.monotonic()
        while True:
            try:
                self.tour(time.monotonic())
            except Exception as e:  # le gardien ne doit jamais s'arrêter
                print("gardien :", repr(e), flush=True)
            time.sleep(1)

    def tour(self, t):
        c = self.centrale()
        if t - self.mesure >= 60:
            self.mesure = t
            self.releve(c)
        if c is None:
            self.panne = None
            return
        if c.ok():
            if self.panne is not None:
                self.j.note("liaison", f"Centrale revenue après {round(t - self.panne)} s" if self.vu else "Centrale reliée")
            elif not self.vu:
                self.j.note("liaison", "Centrale reliée")
            self.panne, self.vu, self.k = None, True, 0
            return
        if self.panne is None:
            self.panne, self.k, self.fort = t, 0, 0
            # au démarrage, le système est peut-être encore en train de se relier
            self.prochain = t if self.vu else max(t, self.debut + self.DEPART)
            s = signal()
            if self.vu:
                self.j.note("liaison", "La centrale ne répond plus : son Wi-Fi est perdu" if s == 0 else
                            f"La centrale ne répond plus, mais son Wi-Fi est là ({s} dBm)" if s else "La centrale ne répond plus")
            self.releve(c)
        if t < self.prochain or c.cvi or not self.w.etat(True)["n"]:
            return
        if self.k < len(self.ESSAIS):
            niveau = self.ESSAIS[self.k][1]
        else:
            niveau = 3 if t - self.fort >= self.FORT else 1
        if self.bon and niveau != 3 and self.k >= len(self.ESSAIS):
            # le Wi-Fi est là, la puce a été rallumée, et toujours rien : c'est la centrale qui est bloquée
            self.j.note("liaison", "Le Wi-Fi est bon mais la centrale ne répond pas : débranche-la 10 secondes")
            self.prochain, self.bon = t + self.FORT, False
            return
        r = self.w.repare(niveau)
        self.bon = bool(r and r.get("r") == "ok")
        t = time.monotonic()
        if r is None:  # quelqu'un est en train de changer le Wi-Fi
            self.prochain = t + 5
            return
        self.k += 1
        k = self.k
        if niveau > 1:
            self.fort = t
        if r.get("r") == "rien":
            self.prochain = t + self.PETIT
            return
        if r.get("r") == "ok" and self.k == 1:
            self.k = 2  # le Wi-Fi est bon : couper « Trains » n'aiderait pas, sauf à rallumer la puce
        self.prochain = t + (self.ESSAIS[self.k][0] if self.k < len(self.ESSAIS) else self.PETIT)
        if k <= len(self.ESSAIS) or niveau > 1:
            self.j.note("liaison", f"Wi-Fi de la centrale retrouvé, essai {k}" if r.get("r") == "ok" else f"Wi-Fi de la centrale pas retrouvé, essai {k}")
        if r.get("r") == "ok":
            self.prochain = max(self.prochain, t + 8)  # le temps qu'elle réponde

    def releve(self, c):
        """Une ligne par minute : de quoi voir venir une coupure."""
        L, faible = self.sante()
        s, m = signal(), c.resume() if c else {}
        if s is not None:
            L.append(f"Z21 Wi-Fi {s} dBm" if s else "Z21 Wi-Fi lost")
        if m.get("ok") and "ma" in m:
            L.append(f"track {m['ma']} mA")
        if L:
            self.j.note("technique", "Raspberry: " + ", ".join(L))
        if faible != self.faible:
            self.faible = faible
            self.j.note("liaison", "Alimentation du Raspberry trop faible : change de chargeur ou de câble" if faible else "Alimentation du Raspberry redevenue bonne")
