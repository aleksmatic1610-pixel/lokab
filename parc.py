"""Le parc de locos, commun à tous les appareils, rangé dans un seul fichier.

Chaque loco porte le numéro de sa dernière modification : un appareil ne redemande que ce qui a changé.
Chaque champ est envoyé seul, donc deux appareils qui changent deux choses différentes ne s'écrasent pas.
"""
import json
import os
import re
import secrets
import threading
import time

ID = re.compile(r"^[\w-]{1,40}$")
FICHE = {"cie", "no", "mod", "adr", "nez", "c1", "lum", "tags", "img", "sil", "photo", "pose", "typ", "cab", "vit", "vmax",
         "lim", "dec", "crans", "actif", "grue", "inv", "rail", "tours", "fx", "ff"}
CHAMPS = FICHE | {"r.nf", "r.mom", "r.pin", "r.dur", "r.ic", "r.cv"}
LOCOS_MAX, COPIES = 500, 14
# un Raspberry neuf commence avec une seule loco, à l'adresse d'usine habituelle
DEPART = {"cie": "Loco", "no": "3", "mod": "", "adr": 3, "nez": 1, "c1": "#2f62b5", "tags": [], "lum": [],
          "r.nf": {"0": "Phares", "1": "Cabine", "2": "Klaxon", "3": "Cloche", "4": "Moteur", "5": "Attelage", "6": "Manœuvre", "7": "Muet"},
          "r.mom": {"2": True}, "r.pin": [0, 1, 2, 3, 4, 5, 6]}


class Refus(Exception):
    """code HTTP, raison"""


def pose(chemin, objet):
    """Écrit à côté puis remplace : une coupure ne laisse jamais un fichier à moitié écrit."""
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    tmp = chemin + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(objet, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, chemin)


def menage(dossier, garde):
    for f in sorted(os.listdir(dossier))[:-garde]:
        os.remove(os.path.join(dossier, f))


def champs(d):
    if not isinstance(d, dict) or not set(d) <= CHAMPS:
        raise ValueError
    a = d.get("adr", 1)
    if type(a) is not int or not 1 <= a <= 9999:
        raise ValueError
    return d


def neuf():
    """La clé est différente sur chaque Raspberry : un appareil voit ainsi qu'il a changé de parc."""
    return {"cle": secrets.token_hex(4), "v": 1, "L": [{"id": "loco3", "v": 1, "f": json.loads(json.dumps(DEPART))}], "etq": []}


class Parc:
    def __init__(self, dossier):
        self.f = os.path.join(dossier, "parc.json")
        self.prec = self.f + ".prec"
        self.copies = os.path.join(dossier, "parc-copies")
        self.v = threading.Lock()
        try:
            with open(self.f, encoding="utf-8") as f:
                self.p = json.load(f)
        except FileNotFoundError:
            self.p = neuf()
            pose(self.f, self.p)
        except ValueError:
            self.p = self.secours()

    def secours(self):
        """Fichier abîmé (carte SD) : on le met de côté et on reprend la version d'avant, sinon la dernière copie lisible, sous une nouvelle clé."""
        os.replace(self.f, self.f + ".abime")
        print("parc.json illisible, mis de côté", flush=True)
        copies = sorted(os.listdir(self.copies), reverse=True) if os.path.isdir(self.copies) else []
        for f in [self.prec, *(os.path.join(self.copies, c) for c in copies)]:
            try:
                with open(f, encoding="utf-8") as g:
                    return {**json.load(g), "cle": secrets.token_hex(4)}
            except (OSError, ValueError):
                pass
        return neuf()

    def numero(self):
        return f"{self.p['cle']}.{self.p['v']}"

    def lis(self, cle="", depuis=0):
        with self.v:
            p = self.p
            if cle != p["cle"] or depuis > p["v"]:
                depuis = 0
            return {"cle": p["cle"], "v": p["v"], "ids": [l["id"] for l in p["L"]], "etq": p["etq"],
                    "L": {l["id"]: l["f"] for l in p["L"] if l["v"] > depuis}}

    def change(self, d, admin, roule):
        """Rend le numéro d'avant et d'après, et les locos laissées telles quelles parce qu'elles roulent ou n'existent plus."""
        L, sup, etq = d.get("L") or {}, d.get("sup") or [], d.get("etq")
        if not isinstance(L, dict) or not isinstance(sup, list) or not all(isinstance(i, str) and ID.match(i) for i in [*L, *sup]):
            raise ValueError
        if etq is not None and not (isinstance(etq, list) and len(etq) <= 300 and all(isinstance(t, str) and 0 < len(t) <= 40 for t in etq)):
            raise ValueError
        for x in L.values():
            if not isinstance(x, dict):
                raise ValueError
            champs(x.get("f"))
        if not admin and (L or sup or etq is not None):  # un invité regarde, sans rien changer
            raise Refus(403, "réservé aux admins")
        with self.v:
            if d.get("cle") != self.p["cle"]:
                raise Refus(409, "autre parc")
            # on travaille sur une copie : si l'écriture échoue, rien n'a changé
            p = {**self.p, "L": [{**l, "f": dict(l["f"])} for l in self.p["L"]]}
            avant, refus, ch = p["v"], [], False
            n = avant + 1
            for i, x in L.items():
                l = next((l for l in p["L"] if l["id"] == i), None)
                f = x["f"]
                if l is None:
                    if not x.get("neuf") or "adr" not in f or len(p["L"]) >= LOCOS_MAX:
                        refus.append(i)
                        continue
                    l = {"id": i, "f": {}}
                    p["L"].append(l)
                elif "adr" in f and f["adr"] != l["f"].get("adr") and roule(l["f"].get("adr")):
                    refus.append(i)
                    continue
                for k, v in f.items():
                    if v is None:
                        l["f"].pop(k, None)
                    else:
                        l["f"][k] = v
                l["v"], ch = n, True
            for i in sup:
                l = next((l for l in p["L"] if l["id"] == i), None)
                if l and (roule(l["f"].get("adr")) or len(p["L"]) == 1):
                    refus.append(i)
                elif l:
                    p["L"].remove(l)
                    ch = True
            if etq is not None and etq != p["etq"]:
                p["etq"], ch = etq, True
            if ch:
                p["v"] = n
                self.copie()
                if os.path.exists(self.f):  # la version d'avant reste à côté, sans la recopier
                    if os.path.exists(self.prec):
                        os.remove(self.prec)
                    os.link(self.f, self.prec)
                pose(self.f, p)
                self.p = p
            return {"cle": p["cle"], "avant": avant, "v": p["v"], "refus": refus}

    def copie(self):
        """Avant le premier changement du jour, on garde le parc de la veille."""
        c = os.path.join(self.copies, time.strftime("%Y-%m-%d") + ".json")
        if self.p["L"] and not os.path.exists(c):
            pose(c, self.p)
            menage(self.copies, COPIES)
