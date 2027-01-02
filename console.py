"""La console de la page : une vraie session du Raspberry, ouverte par pi/wifi_root.py. Le serveur ne fait que passer ce qui est tapé et affiché.

Une seule à la fois, pour un seul compte : s'il perd le Wi-Fi ou change d'appareil, il la retrouve où elle en était.
Ce qui est tapé n'est jamais noté nulle part."""
import base64
import os
import socket
import struct
import threading
import time

PRISE = os.environ.get("POSTE_CONSOLE", "/run/lokab-console.sock")
GARDE = 200_000    # ce qu'on peut relire en revenant
REPOS = 15 * 60    # sans rien taper ni rien afficher, elle se ferme


class Console:
    def __init__(self, reseaux, journal):
        self.reseaux, self.j = reseaux, journal
        self.v = threading.Condition()
        self.s = None        # la session ouverte
        self.qui = None      # id du compte
        self.nom = ""
        self.b, self.n = b"", 0  # les derniers octets affichés, et combien depuis le début
        self.t = 0
        self.num = 0
        self.ouvre_v = threading.Lock()
        threading.Thread(target=self.veille, daemon=True).start()

    def ouvre(self, i, nom, l, c):
        """ok, prise (quelqu'un d'autre s'en sert) ou echec."""
        with self.ouvre_v:
            with self.v:
                if self.s:
                    return "ok" if self.qui == i else "prise"
            r = self.reseaux.demande({"op": "console"}, 40).get("r")
            if r != "ok":
                return "echec"
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                s.settimeout(5)
                s.connect(PRISE)
                s.settimeout(None)
            except OSError:
                s.close()
                return "echec"
            with self.v:
                self.s, self.qui, self.nom, self.b, self.n, self.t = s, i, nom, b"", 0, time.monotonic()
                self.num += 1
            self.taille(i, l, c)
            threading.Thread(target=self.ecoute, args=(s,), daemon=True).start()
            self.j.note("app", f"Console ouverte, par {nom}")
            return "ok"

    def ecoute(self, s):
        while True:
            try:
                x = s.recv(65536)
            except OSError:
                x = b""
            with self.v:
                if self.s is not s:
                    return
                if not x:
                    return self._fin()
                self.b, self.n, self.t = (self.b + x)[-GARDE:], self.n + len(x), time.monotonic()
                self.v.notify_all()

    def _fin(self):
        """Avec le verrou."""
        if not self.s:
            return
        try:
            self.s.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.s.close()
        self.s = None
        self.j.note("app", f"Console fermée, par {self.nom}")
        self.v.notify_all()

    def ferme(self, i):
        with self.v:
            if self.qui == i:
                self._fin()

    def lis(self, i, num, n, delai=20):
        """Ce qui s'est affiché depuis l'octet n ; attend s'il n'y a rien de neuf. None : ce n'est pas sa console."""
        with self.v:
            if self.qui != i:
                return None
            if num != self.num:
                num, n = self.num, 0
            self.v.wait_for(lambda: self.n > n or not self.s or self.num != num, delai)
            if self.qui != i:
                return None
            debut = self.n - len(self.b)
            neuf = self.num != num or n < debut or n > self.n  # il manque un bout : la page repart d'un écran vide
            return {"num": self.num, "n": self.n, "neuf": neuf or n == 0, "ouverte": bool(self.s),
                    "d": base64.b64encode(self.b if neuf else self.b[n - debut:]).decode()}

    def envoie(self, i, sorte, octets):
        with self.v:
            s = self.s if self.qui == i else None
            if s:
                self.t = time.monotonic()
        if not s:
            return False
        try:
            for k in range(0, len(octets), 4096):
                x = octets[k:k + 4096]
                s.sendall(struct.pack(">BH", sorte, len(x)) + x)
            return True
        except OSError:
            return False

    def tape(self, i, texte):
        return self.envoie(i, 0, texte.encode("utf-8", "ignore"))

    def taille(self, i, l, c):
        return self.envoie(i, 1, struct.pack(">HH", l, c))

    def veille(self):
        while True:
            time.sleep(5)
            with self.v:
                if self.s and time.monotonic() - self.t > REPOS:
                    self._fin()
