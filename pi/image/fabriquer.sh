#!/bin/bash
# Fabrique l'image publique Lokab OS sur un Mac, a partir de l'image officielle de Raspberry Pi. Rien ne vient d'un Raspberry deja utilise.
# Usage : fabriquer.sh image-officielle.img.xz sortie.img.xz
set -euo pipefail
export COPYFILE_DISABLE=1
OFFICIELLE=$(cd "$(dirname "$1")" && pwd)/$(basename "$1"); SORTIE=$2; cd "$(dirname "$0")/../.."
SHA=32c714792587ada27dc9fb56fce9fe6f5232705d2321635ee6866078427e8e34
[ "$(shasum -a 256 "$OFFICIELLE" | cut -c1-64)" = $SHA ] || { echo "ERREUR: ce n'est pas l'image officielle attendue"; exit 1; }
T=$(mktemp -d); DISQUE=""
fin() { [ -n "$DISQUE" ] && hdiutil detach -quiet "$DISQUE" || true; rm -rf "$T"; }; trap fin EXIT
xz -dkc -T0 "$OFFICIELLE" >"$T/lokab.img"
DISQUE=$(hdiutil attach -nobrowse -mountrandom "$T" "$T/lokab.img" | awk 'NR==1{print $1}')
B=$(mount | awk -v d="${DISQUE}s1" '$1==d{sub(/^[^ ]+ on /,"");sub(/ \([^(]*$/,"");print}'); [ -f "$B/cmdline.txt" ]
source outils/assemble.sh; assemble "$B/lokab/app"
cp -X pi/image/premier.sh "$B/lokab/"; cp -X pi/image/README.txt "$B/"
HACHE=$(openssl passwd -6 Trains); sed "s|@HACHE@|$HACHE|" pi/image/user-data >"$B/user-data"
printf 'instance-id: lokab-os\n' >"$B/meta-data"
sed -i '' -e 's/$/ cfg80211.ieee80211_regdom=FR ds=nocloud;i=lokab-os/' "$B/cmdline.txt"
[ "$(grep -c . "$B/cmdline.txt")" = 1 ]
find "$B" \( -name '._*' -o -name .DS_Store \) -delete; rm -rf "$B/.fseventsd" "$B/.Trashes" "$B/.Spotlight-V100"; sync
hdiutil detach -quiet "$DISQUE"; DISQUE=""
[ -n "${GARDE:-}" ] && cp -c "$T/lokab.img" "$GARDE"
mkdir -p "$(dirname "$SORTIE")"; xz -T0 -6 -c "$T/lokab.img" >"$SORTIE"
(cd "$(dirname "$SORTIE")" && shasum -a 256 "$(basename "$SORTIE")" >"$(basename "$SORTIE").sha256")
ls -lh "$SORTIE"
