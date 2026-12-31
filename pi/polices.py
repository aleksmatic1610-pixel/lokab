#!/usr/bin/env python3
"""Range les polices Barlow (licence libre OFL) dans pi/polices, pour que le Raspberry marche sans Internet."""
import os, re, subprocess
ICI = os.path.join(os.path.dirname(os.path.abspath(__file__)), "polices")
URL = "https://fonts.googleapis.com/css2?family=Barlow+Semi+Condensed:wght@600;700&family=Barlow:wght@400;500;600&display=swap"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/140.0 Safari/537.36"
def prend(u):
    return subprocess.run(["curl", "-fsS", "-m", "15", "-A", UA, u], check=True, capture_output=True).stdout
sortie = []
for sorte, bloc in re.findall(r"/\* ([\w-]+) \*/\s*(@font-face \{.*?\})", prend(URL).decode(), re.S):
    if sorte not in ("latin", "latin-ext"):
        continue
    u = re.search(r"url\((https://fonts\.gstatic\.com/[^)]+\.woff2)\)", bloc)[1]
    fam = re.search(r"font-family: '([^']+)'", bloc)[1].replace(" ", "-").lower()
    gras = re.search(r"font-weight: (\d+)", bloc)[1]
    nom = f"{fam}-{gras}-{sorte}.woff2"
    d = prend(u)
    assert d[:4] == b"wOF2", nom
    with open(os.path.join(ICI, nom), "wb") as f:
        f.write(d)
    sortie.append(bloc.replace(u, nom))
with open(os.path.join(ICI, "polices.css"), "w") as f:
    f.write("\n".join(sortie) + "\n")
print(len(sortie), "polices")
