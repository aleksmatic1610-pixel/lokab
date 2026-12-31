"""La page « Mise à jour ». Le serveur cherche ou reçoit un paquet, puis le confie à pi/maj_root.py, qui seul vérifie la signature et installe.

Lokab ne contacte Internet qu'ici, et seulement quand un admin appuie sur « Chercher » ou « Installer »."""
import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request

ICI = os.path.dirname(os.path.abspath(__file__))
CHEMIN = os.environ.get("POSTE_MAJ", "/run/lokab-maj.sock")
MAXI = 30_000_000


def texte(nom):
    try:
        with open(os.path.join(ICI, nom), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


VERSION = texte("version.txt") or "0.0.0"
DEPOT = texte("depot.txt")
SITE = os.environ.get("POSTE_MAJ_SITE") or (f"https://github.com/{DEPOT}/releases/latest/download" if re.fullmatch(r"[\w-]+/[\w.-]+", DEPOT) else "")


def numero(v):
    return tuple(map(int, v.split("."))) if re.fullmatch(r"\d{1,4}(\.\d{1,4}){2}", str(v)) else (0,)


class Maj:
    def __init__(self, donnees):
        self.d = os.path.join(donnees, "maj")
        self.v = threading.Lock()
        self.occupe = ""  # cherche, installe ou revient
        self.neuf = None  # {"v", "quoi"} : la version publiée
        self.quand = 0
        self.fin = None   # {"op", "r", "v"} : le dernier résultat

    def demande(self, op, delai=20):
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(delai)
                s.connect(CHEMIN)
                s.sendall(json.dumps({"op": op}).encode() + b"\n")
                b = b""
                while not b.endswith(b"\n") and len(b) < 20_000:
                    x = s.recv(4096)
                    if not x:
                        break
                    b += x
            r = json.loads(b)
            return r if isinstance(r, dict) else {"r": "echec"}
        except (OSError, ValueError):
            return {"r": "echec"}

    def etat(self, admin):
        r = {"v": VERSION, "dispo": os.path.exists(CHEMIN), "site": bool(SITE)}
        if admin:
            e = self.demande("etat", 8) if r["dispo"] else {}
            with self.v:
                if self.occupe and time.monotonic() - self.quand > 300:  # jamais bloqué pour toujours
                    self.occupe = ""
                r.update(occupe=self.occupe, neuf=self.neuf, fin=self.fin, avant=e.get("avant"), pose=e.get("fin"))
        return r

    def prend(self, nom, maxi):
        with urllib.request.urlopen(urllib.request.Request(f"{SITE}/{nom}", headers={"User-Agent": "Lokab"}), timeout=20) as f:
            b = f.read(maxi + 1)
        if len(b) > maxi:
            raise ValueError
        return b

    def range(self, octets):
        os.makedirs(self.d, exist_ok=True)
        tmp = os.path.join(self.d, ".paquet.tmp")
        with open(tmp, "wb") as f:
            f.write(octets)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, os.path.join(self.d, "paquet"))

    def lance(self, op, octets=None):
        """Répond tout de suite ; la page revient lire le résultat. Lokab redémarre pendant l'installation."""
        with self.v:
            if self.occupe:
                return False
            self.occupe, self.fin, self.quand = op, None, time.monotonic()
        threading.Thread(target=self._fais, args=(op, octets), daemon=True).start()
        return True

    def _fais(self, op, octets):
        r, v = "echec", None
        try:
            if op == "cherche":
                d = json.loads(self.prend("version.json", 20_000))
                v, q = d.get("v"), d.get("quoi")
                if numero(v) == (0,):
                    raise ValueError
                q = {k: str(t)[:1500] for k, t in q.items() if re.fullmatch("[a-z]{2}(-[A-Z][a-z]{3})?", k)} if isinstance(q, dict) else {}
                self.neuf = {"v": v, "quoi": q} if numero(v) > numero(VERSION) else None
                r = "ok"
            else:
                if op == "installe":
                    self.range(octets if octets is not None else self.prend("lokab.maj", MAXI))
                x = self.demande(op, 60)
                r, v = x.get("r", "echec"), x.get("v")
        except urllib.error.HTTPError as e:
            r = "rien" if e.code == 404 else "internet"
        except OSError:
            r = "internet" if op == "cherche" or octets is None else "echec"
        except (ValueError, AttributeError):
            r = "rien"
        with self.v:
            # installation acceptée : on reste occupé jusqu'au redémarrage
            if op == "cherche" or r != "ok":
                self.occupe = ""
            self.fin = {"op": op, "r": r, "v": v}
        print(f"mise à jour : {op} {r} {v or ''}", flush=True)
