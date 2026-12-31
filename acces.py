"""Codes et sessions. Le code est vérifié ici, jamais par la page, et n'en ressort sous aucune forme.

Un appareil qui a donné le bon code reçoit une clé au hasard dans un cookie que la page ne peut pas lire.
Seule l'empreinte de cette clé est gardée : lire sessions.json ne permet pas d'entrer.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import time

CODE = re.compile(r"^[0-9]{4,8}\Z")
VIE = 400 * 86400
NOM = "lokab"  # suivi d'un « s » pour l'adresse chiffrée : sa clé ne part jamais en clair


def lent(code, sel):
    return hashlib.scrypt(code.encode(), salt=bytes.fromhex(sel), n=2**14, r=8, p=1, dklen=32).hex()


def a_code(c):
    return bool(c.get("k"))


def pose_code(c, code):
    c.pop("k", None)
    c["dem"] = False
    if code:
        s = secrets.token_hex(16)
        c["k"] = {"s": s, "h": lent(code, s)}


def bon_code(c, code):
    return isinstance(code, str) and bool(CODE.match(code)) and hmac.compare_digest(lent(code, c["k"]["s"]), c["k"]["h"])


class Essais:
    """Après 5 mauvais codes, l'attente commence à 30 secondes et double, jusqu'à 15 minutes."""
    def __init__(self):
        self.d = {}

    def attente(self, i):
        return max(0, int(self.d.get(i, (0, 0))[1] - time.monotonic() + 0.999))

    def rate(self, i):
        n = self.d.get(i, (0, 0))[0] + 1
        self.d[i] = (n, time.monotonic() + min(900, 30 * 2 ** min(n - 5, 9)) if n >= 5 else 0)

    def bon(self, i):
        self.d.pop(i, None)


class Sessions:
    def __init__(self, dossier):
        self.f = os.path.join(dossier, "sessions.json")
        try:
            with open(self.f, encoding="utf-8") as f:
                self.d = json.load(f)
        except (OSError, ValueError):
            self.d = {}

    def ecris(self):
        t = time.time()
        self.d = {k: s for k, s in self.d.items() if t - s["t"] < VIE}
        os.makedirs(os.path.dirname(self.f), exist_ok=True)
        with open(os.open(self.f + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump(self.d, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(self.f + ".tmp", self.f)

    @staticmethod
    def cle(entete, sur=False):
        """La clé du cookie, sous forme d'empreinte."""
        m = re.search(rf"(?:^|;\s*){NOM}{'s' if sur else ''}=([\w-]{{20,100}})(?:;|$)", entete or "")
        return m and hashlib.sha256(m[1].encode()).hexdigest()

    def qui(self, entete, sur=False):
        s = self.d.get(self.cle(entete, sur))
        return s["i"] if s and time.time() - s["t"] < VIE else None

    def ouvre(self, i, sur=False):
        j = secrets.token_urlsafe(32)
        self.d[hashlib.sha256(j.encode()).hexdigest()] = {"i": i, "t": time.time()}
        L = sorted((k for k, s in self.d.items() if s["i"] == i), key=lambda k: self.d[k]["t"])
        for k in L[:-30]:
            del self.d[k]
        self.ecris()
        return self.biscuit(j, VIE, sur)

    @staticmethod
    def biscuit(j, duree, sur):
        return f"{NOM}{'s' if sur else ''}={j}; Path=/; Max-Age={duree}; HttpOnly; SameSite=Strict" + ("; Secure" if sur else "")

    def ferme(self, entete, sur=False):
        if self.d.pop(self.cle(entete, sur), None):
            self.ecris()
        return self.biscuit("", 0, sur)

    def chasse(self, i, sauf=None, sur=False):
        """Toutes les sessions d'un compte, sauf celle de l'appareil qui le demande."""
        k0 = self.cle(sauf, sur)
        n = len(self.d)
        self.d = {k: s for k, s in self.d.items() if s["i"] != i or k == k0}
        if len(self.d) != n:
            self.ecris()


def oubli(comptes, dossier, chemin="/boot/firmware/lokab-oubli.txt"):
    """Code admin oublié : un fichier lokab-oubli.txt posé sur la carte SD, avec le nom du compte. Il ne sert qu'une fois."""
    try:
        with open(chemin, encoding="utf-8-sig") as f:
            t = f.read(200)
        marque = hashlib.sha256((t + str(os.stat(chemin).st_mtime)).encode()).hexdigest()
    except (OSError, ValueError):
        return None
    fait = os.path.join(dossier, "oubli-fait")
    try:
        with open(fait, encoding="utf-8") as f:
            if f.read() == marque:
                return None
    except OSError:
        pass
    c = next((c for c in comptes if c.get("n", "").casefold() == t.strip().casefold()), None)
    with open(fait, "w", encoding="utf-8") as f:
        f.write(marque)
    if c:
        pose_code(c, None)
    return c
