#!/bin/bash
# Prepare les fichiers d'une version dans sorties/ : lokab.maj (signe) et version.json. Ne met rien en ligne.
# Avant : changer version.txt et ecrire les nouveautes dans nouveautes.json.
set -euo pipefail
cd "$(dirname "$0")/.."; source outils/assemble.sh
CLE="${LOKAB_CLE:-$HOME/.lokab/cle-signature.pem}"; S="${1:-sorties}"; V=$(tr -d '\n' <version.txt)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT; mkdir -p "$S"
assemble "$T/app"
python3 -I - "$T" "$S" "$V" <<'P'
import json, os, sys, zipfile
T, S, V = sys.argv[1:]
with zipfile.ZipFile(T + "/z", "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for ou, D, F in os.walk(T + "/app"):
        for n in sorted(F):
            f = os.path.join(ou, n)
            i = zipfile.ZipInfo(os.path.relpath(f, T + "/app"), (2026, 1, 1, 0, 0, 0))
            i.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(i, open(f, "rb").read())
open(T + "/corps", "wb").write(b"LOKABMAJ1\n" + open(T + "/z", "rb").read())
json.dump({"v": V, "quoi": json.load(open("nouveautes.json", encoding="utf-8"))}, open(S + "/version.json", "w", encoding="utf-8"), ensure_ascii=False)
P
openssl pkeyutl -sign -inkey "$CLE" -rawin -in "$T/corps" -out "$T/signature"
openssl pkeyutl -verify -pubin -inkey pi/cle-publique.pem -rawin -in "$T/corps" -sigfile "$T/signature" >/dev/null
{ printf 'LOKABMAJ1\n'; cat "$T/signature" "$T/z"; } >"$S/lokab.maj"
ls -l "$S/lokab.maj" "$S/version.json" | awk '{print $5,$9,$10}'
