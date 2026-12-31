"""Demandes de Wi-Fi de la page Connexion. Tout passe par le petit programme pi/wifi_root.py ; le serveur n'a lui-même aucun droit sur le Wi-Fi."""
import json
import os
import socket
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
                while not b.endswith(b"\n") and len(b) < 200_000:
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
