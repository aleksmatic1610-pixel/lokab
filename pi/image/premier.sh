#!/bin/bash
# Premier demarrage de l'image Lokab : installe l'app et allume le Wi-Fi "Trains". Aucun besoin d'Internet.
# Le compte rendu reste lisible depuis un ordinateur : dossier lokab de la carte SD, fichier journal.txt.
set -u
L=/boot/firmware/lokab; H=/home/lokab
exec > >(tee "$L/journal.txt") 2>&1
echo "Lokab, premier demarrage"
id lokab >/dev/null 2>&1 || { echo "ERREUR: utilisateur lokab absent"; exit 1; }
install -d -o lokab -g lokab -m 755 "$H/app"; install -d -o lokab -g lokab -m 700 "$H/donnees" "$H/donnees/locos"
cp -R "$L/app/." "$H/app/"; chown -R lokab:lokab "$H/app"; find "$H/app" -type d -exec chmod 755 {} +; find "$H/app" -type f -exec chmod 644 {} +
# une seule loco pour commencer, a l'adresse d'usine habituelle ; la cle du parc est differente sur chaque Raspberry
if [ ! -f "$H/donnees/parc.json" ]; then
  printf '{"cle":"%s","v":1,"L":[{"id":"loco3","v":1,"f":{"cie":"Loco","no":"3","mod":"","adr":3,"nez":1,"c1":"#2f62b5","tags":[],"lum":[],"r.nf":{"0":"Phares","1":"Cabine","2":"Klaxon","3":"Cloche","4":"Moteur","5":"Attelage","6":"Manœuvre","7":"Muet"},"r.mom":{"2":true},"r.pin":[0,1,2,3,4,5,6]}}],"etq":[]}' "$(od -An -N4 -tx1 /dev/urandom | tr -d ' ')" >"$H/donnees/parc.json"
  chown lokab:lokab "$H/donnees/parc.json"; chmod 600 "$H/donnees/parc.json"
fi
rfkill unblock wifi; for f in /var/lib/systemd/rfkill/*:wlan; do [ -e "$f" ] && echo 0 >"$f"; done
LOKAB_IMAGE=1 LOKAB_MDP=12345678 bash "$L/app/installer.sh"
J=/var/lib/lokab-installation/etat
source "$L/app/ap0.sh"
systemctl daemon-reload; systemctl enable lokab-ap0
AP=""
for i in 1 2 3 4 5; do
  nmcli device disconnect wlan0 >/dev/null 2>&1   # la puce doit etre libre pour creer ap0
  systemctl reset-failed lokab-ap0 2>/dev/null; systemctl start lokab-ap0 && { AP=1; echo "interface OK (essai $i)" | tee -a "$J"; break; }
  sleep 3
done
[ -n "$AP" ] || { echo "ERREUR: deuxieme interface Wi-Fi" | tee -a "$J"; iw dev; rfkill; journalctl -u lokab-ap0 -n 20 --no-pager; dmesg | grep -iE 'brcm|wlan|ap0' | tail -20; }
nmcli connection reload; LOKAB_IMAGE=1 bash "$L/app/installer_wifi.sh"; bash "$L/app/installer_maj.sh"
for i in 1 2 3 4 5; do nmcli -w 20 connection up Trains && { echo "wifi OK" | tee -a "$J"; break; }; sleep 3; done
cat "$J"; nmcli -f DEVICE,TYPE,STATE,CONNECTION device; systemctl is-active lokab lokab-wifi.socket lokab-maj.socket; echo FINI; sync
