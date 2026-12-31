#!/bin/bash
# Envoie la dernière version de Lokab sur le Raspberry. Les données (comptes, photos) n'y sont jamais écrasées.
set -euo pipefail
cd "$(dirname "$0")/.."
SSH=(ssh -4 -i "$HOME/.ssh/lokab_ed25519" -o IdentitiesOnly=yes -o BatchMode=yes)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
source outils/assemble.sh; assemble "$T/app"
"${SSH[@]}" lokab@lokab.local 'mkdir -p ~/app ~/donnees/locos'
rsync -a --delete -e "${SSH[*]}" "$T/app/" lokab@lokab.local:app/
[ ! -d maquette/locos ] || rsync -a --ignore-existing --exclude '.*' -e "${SSH[*]}" maquette/locos/ lokab@lokab.local:donnees/locos/
"${SSH[@]}" lokab@lokab.local 'if systemctl is-enabled -q lokab 2>/dev/null; then sudo -n systemctl restart lokab; fi; ls ~/app ~/donnees/locos'
