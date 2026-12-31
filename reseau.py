"""Ce que Lokab sait de ses réseaux : ses propres adresses, les noms acceptés, et l'adresse chiffrée (https)."""
import ipaddress
import os
import re
import socket
import ssl
import struct
import subprocess
import sys
from http.server import ThreadingHTTPServer

# les noms donnés à « lokab » par le Raspberry et par les box ; aucun ne peut être acheté par quelqu'un sur Internet
NOMS = re.compile(r"^(localhost|lokab(-\d{1,2})?(\.(local|home|lan|internal|localdomain|home\.arpa|fritz\.box))?)\Z")


def cartes():
    """Nom de chaque carte réseau : (adresse, masque). Ne marche que sur le Raspberry."""
    L = {}
    try:
        import fcntl
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            for _, n in socket.if_nameindex():
                try:
                    L[n] = tuple(socket.inet_ntoa(fcntl.ioctl(s, c, struct.pack("256s", n.encode()))[20:24]) for c in (0x8915, 0x891B))
                except OSError:
                    pass
    except (ImportError, OSError):
        pass
    return L


def maison(c=None):
    """Les adresses du Raspberry sur le réseau de la maison, par le câble."""
    return [a for n, (a, _) in sorted((cartes() if c is None else c).items()) if n.startswith(("eth", "en")) and not a.startswith("169.254.")]


def voisins(c=None):
    """Les adresses où une centrale peut se trouver : celles des petits réseaux du Raspberry, sauf le Wi-Fi qu'il émet."""
    L = []
    for n, (a, m) in (cartes() if c is None else c).items():
        r = ipaddress.ip_network(f"{a}/{m}", strict=False)
        if n != "ap0" and r.is_private and not r.is_loopback and 22 <= r.prefixlen <= 30:
            L += [str(x) for x in r.hosts() if str(x) != a]
    return L


def hote_ok(hote, ici, port):
    """Le nom tapé dans le navigateur doit être celui de Lokab, ou l'adresse par laquelle la demande est arrivée.
    Un site d'Internet qui se ferait passer pour Lokab garde son propre nom : il est refusé."""
    n, _, p = (hote or "").lower().partition(":")
    return (n == ici or bool(NOMS.match(n))) and p in ("", str(port))


def certificat(dossier):
    """Un cadenas propre à ce Raspberry, créé ici et gardé ici. Rend (certificat, clé), ou None s'il n'a pas pu être fait."""
    d = os.path.join(dossier, "cadenas")
    c, k = os.path.join(d, "certificat.pem"), os.path.join(d, "cle.pem")
    ssl_ = lambda *a: subprocess.run(["openssl", *a], capture_output=True, timeout=60).returncode == 0
    try:
        if os.path.exists(c) and os.path.exists(k) and ssl_("x509", "-in", c, "-noout", "-checkend", str(30 * 86400)):
            return c, k
        os.makedirs(d, mode=0o700, exist_ok=True)
        noms = "DNS:lokab.local,DNS:lokab.home,DNS:lokab.lan,DNS:lokab,IP:10.42.0.1"
        # 820 jours : au-delà, les iPhone refusent
        if not ssl_("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "820", "-subj", "/CN=Lokab",
                    "-addext", "subjectAltName=" + noms, "-addext", "extendedKeyUsage=serverAuth", "-keyout", k + ".tmp", "-out", c + ".tmp"):
            return None
        os.chmod(k + ".tmp", 0o600)
        os.replace(k + ".tmp", k)
        os.replace(c + ".tmp", c)
        return c, k
    except (OSError, subprocess.SubprocessError):
        return None


class Chiffre(ThreadingHTTPServer):
    """Le même serveur, chiffré. Chaque poignée de main se fait à part : un appareil lent ne bloque pas les autres."""
    daemon_threads = True

    def __init__(self, adresse, gestion, cert):
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.tls.minimum_version = ssl.TLSVersion.TLSv1_2
        self.tls.load_cert_chain(*cert)
        super().__init__(adresse, gestion)

    def finish_request(self, s, de):
        s.settimeout(10)
        try:
            s = self.tls.wrap_socket(s, server_side=True)
        except (OSError, ValueError):
            return
        try:
            super().finish_request(s, de)
        finally:
            try:
                s.close()
            except OSError:
                pass

    def handle_error(self, *a):
        if not isinstance(sys.exc_info()[1], OSError):  # un appareil parti n'est pas une panne
            super().handle_error(*a)


def serre(dossier):
    """Les données ne sont lisibles que par Lokab, aussi celles écrites par les versions d'avant."""
    for ou, D, F in os.walk(dossier):
        for n, droits in [(ou, 0o700)] + [(os.path.join(ou, f), 0o600) for f in F]:
            try:
                if os.stat(n).st_mode & 0o077:
                    os.chmod(n, droits)
            except OSError:
                pass
