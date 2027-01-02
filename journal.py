"""Le journal de Lokab : ce qui s'est passé, pour comprendre une coupure après coup.

Une ligne = [numéro, heure, sorte, texte]. Sortes : liaison, train, app, technique. Jamais de mot de passe ni de code.
Il est gardé dans <données>/journal, en deux fichiers qui se remplacent : sa taille ne grandit pas sans fin.
Sans Internet, le Raspberry n'a pas l'heure juste : le temps écoulé depuis son démarrage corrige les lignes d'aujourd'hui, et la page décale tout sur l'heure du téléphone."""
import collections
import json
import os
import sys
import threading
import time

MAXI = 1_500_000  # octets par fichier
LIGNES = 20_000


def lis(f):
    try:
        with open(f, encoding="utf-8") as g:
            return g.read().strip()
    except (OSError, UnicodeDecodeError):
        return ""


class Journal:
    def __init__(self, dossier):
        self.v, self.f = threading.Lock(), os.path.join(dossier, "journal")
        self.L = collections.deque(maxlen=LIGNES)  # (numéro, heure, sorte, texte, démarrage, secondes depuis le démarrage)
        self.attend, self.dits, self.trains, self.n = [], {}, {}, 0
        self.boot = lis("/proc/sys/kernel/random/boot_id")[:8] or "mac"
        try:
            os.makedirs(self.f, 0o700, exist_ok=True)
        except OSError:
            pass
        for n in ("avant", "actuel"):
            for x in lis(self.chemin(n)).split("\n"):
                try:
                    a = json.loads(x)
                    if len(a) == 6 and type(a[0]) is int and isinstance(a[3], str):
                        self.L.append(tuple(a))
                        self.n = max(self.n, a[0])
                except (ValueError, TypeError):
                    pass  # dernière ligne coupée par une panne de courant
        threading.Thread(target=self.tourne, daemon=True).start()

    def chemin(self, n):
        return os.path.join(self.f, n + ".jsonl")

    def note(self, sorte, texte):
        texte = str(texte).replace("\n", " ").strip()[:400]
        with self.v:
            m = time.monotonic()
            if not texte or sorte == "technique" and m - self.dits.get(texte, -99) < 5:
                return  # la même ligne en rafale ne sert à rien
            if len(self.dits) > 500:
                self.dits.clear()
            self.dits[texte] = m
            self.n += 1
            x = (self.n, round(time.time(), 1), sorte, texte, self.boot, round(m, 1))
            self.L.append(x)
            self.attend.append(x)

    def vitesse(self, a, v, av, nom):
        """Une ligne par seconde et par loco au plus : un doigt sur la manette donne dix ordres par seconde."""
        with self.v:
            q = self.trains.setdefault(a, {"dit": None, "t": -99})
            q["veut"] = (v, av, nom)
        if time.monotonic() - q["t"] > 1 or v <= 0:
            self.dis(a)

    def dis(self, a):
        with self.v:
            q = self.trains[a]
            x = q.get("veut")
            if x == q["dit"]:
                return
            q["dit"], q["t"] = x, time.monotonic()
        v, av, nom = x
        self.note("train", f"Loco {a} : arrêt, par {nom}" if v <= 0 else f"Loco {a} : vitesse {v} en {'avant' if av else 'arrière'}, par {nom}")

    def tourne(self):
        t = 0
        while True:
            time.sleep(1)
            for a in list(self.trains):
                if time.monotonic() - self.trains[a]["t"] > 1:
                    self.dis(a)
            t += 1
            if t % 5 == 0:
                self.ecris()

    def ecris(self):
        """Toutes les 5 secondes, et seulement s'il y a du neuf : la carte SD s'use."""
        with self.v:
            x, self.attend = self.attend, []
            if not x:
                return
            try:
                f = self.chemin("actuel")
                if os.path.exists(f) and os.path.getsize(f) > MAXI:
                    os.replace(f, self.chemin("avant"))
                with open(f, "a", encoding="utf-8") as g:
                    g.write("".join(json.dumps(y, ensure_ascii=False, separators=(",", ":")) + "\n" for y in x))
            except OSError:
                pass  # carte pleine ou abîmée : le journal reste en mémoire

    def donne(self, apres=0, minutes=None, maxi=LIGNES):
        """Les lignes après ce numéro, ou celles des dernières minutes. Les plus récentes si elles sont trop nombreuses."""
        with self.v:
            m, t, L = time.monotonic(), time.time(), []
            for n, h, s, x, b, q in reversed(self.L):
                h = t - (m - q) if b == self.boot else min(h, t)
                if n <= apres or len(L) >= maxi or minutes and h < t - minutes * 60:
                    break
                L.append([n, round(h, 1), s, x])
            return {"l": L[::-1], "n": self.n, "t": round(t, 1)}


class Copie:
    """Ce que les programmes affichent va aussi dans le journal, erreurs comprises."""
    def __init__(self, sortie, journal):
        self.s, self.j, self.r = sortie, journal, ""

    def write(self, t):
        self.s.write(t)
        self.r += t
        *L, self.r = self.r.split("\n")
        for x in L:
            self.j.note("technique", x)
        return len(t)

    def flush(self):
        self.s.flush()


def copie(j):
    sys.stdout, sys.stderr = Copie(sys.stdout, j), Copie(sys.stderr, j)


def sante():
    """Température, et l'alimentation : trop faible, c'est une cause connue de Wi-Fi qui lâche. Vide ailleurs que sur un Raspberry."""
    r, t = [], lis("/sys/class/thermal/thermal_zone0/temp")
    if t.isdigit():
        r.append(f"{int(t) // 1000} °C")
    try:
        D = ["/sys/class/hwmon/" + x for x in os.listdir("/sys/class/hwmon")]
    except OSError:
        D = []
    faible = any(lis(d + "/name") == "rpi_volt" and lis(d + "/in0_lcrit_alarm") == "1" for d in D)
    return r, faible
