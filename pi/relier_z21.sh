#!/bin/bash
# Le Raspberry rejoint le Wi-Fi de la Z21 tout en gardant son propre Wi-Fi "Trains", avec la meme puce.
# Condition de la puce : les deux sur le meme canal. A lancer avec sudo ; "defaire" remet comme avant.
set -u
[ "$(id -u)" = 0 ] || { echo "A lancer avec sudo"; exit 1; }
C=/etc/NetworkManager/system-connections; T=$C/Trains.nmconnection; Z=$C/Z21.nmconnection
MOI=192.168.0.250; Z21=192.168.0.111   # adresse fixe : jamais celle d'un appareil de la maison
J=/var/lib/lokab-installation/z21; : >"$J"; chmod 644 "$J"
note() { echo "$1" | tee -a "$J"; }
[ -f "$T" ] || { note "ERREUR: Wi-Fi Trains absent"; note FINI; exit 1; }

defaire() {
  nmcli connection down Z21 >/dev/null 2>&1; rm -f "$Z"
  sed -i 's/^interface-name=ap0$/interface-name=wlan0/' "$T"
  systemctl disable --now lokab-ap0 >/dev/null 2>&1; iw dev ap0 del 2>/dev/null
  rm -f /etc/systemd/system/lokab-ap0.service /etc/sysctl.d/90-lokab.conf; systemctl daemon-reload
  nmcli connection reload; sleep 2; nmcli connection up Trains >/dev/null && note "Trains remis comme avant"
}
if [ "${1:-}" = defaire ]; then defaire; note FINI; exit 0; fi

echo "Recherche du Wi-Fi de la Z21 (Trains se coupe un instant)..."
# la puce ne cherche pas les autres reseaux pendant qu'elle emet
nmcli connection down Trains >/dev/null 2>&1
retour() { note "$1"; nmcli connection up Trains >/dev/null 2>&1; note FINI; exit 1; }
NOM=""
for i in 1 2 3 4 5 6; do
  L=$(nmcli -t -f SSID,CHAN dev wifi list --rescan yes ifname wlan0 2>/dev/null | grep '^Z21' | sort -u)
  [ -n "$L" ] && break; sleep 4
done
[ "$(echo "$L" | grep -c .)" = 1 ] || retour "ERREUR: Wi-Fi de la Z21 introuvable, ou plusieurs"
NOM=${L%:*}; CANAL=${L##*:}
[[ "$CANAL" =~ ^([1-9]|1[0-3])$ ]] || retour "ERREUR: canal inattendu ($CANAL)"
if ping -c 2 -W 1 -I eth0 $MOI >/dev/null 2>&1; then retour "ERREUR: $MOI est deja pris dans la maison"; fi
echo; echo "Reseau trouve : $NOM (canal $CANAL)"
echo "Tape le mot de passe ecrit a l'arriere de la Z21 (rien ne s'affiche)."
while :; do read -rsp "Mot de passe de la Z21 : " MDP; echo
  [[ "$MDP" =~ ^[A-Za-z0-9_.!-]{8,63}$ ]] && break; echo "8 a 63 lettres ou chiffres, recommence."; done

echo "1/3 Deuxieme interface Wi-Fi"
source "$(dirname "$(readlink -f "$0")")/ap0.sh"
( umask 077; cat >"$Z" <<NM
[connection]
id=Z21
type=wifi
interface-name=wlan0
autoconnect=true

[wifi]
mode=infrastructure
ssid=$NOM
powersave=2

[wifi-security]
key-mgmt=wpa-psk
psk=$MDP

[ipv4]
method=manual
address1=$MOI/32
route1=$Z21/32
never-default=true
may-fail=false

[ipv6]
method=disabled
NM
)
unset MDP; chmod 600 "$Z"
nmcli connection down Trains >/dev/null 2>&1
sed -i "s/^interface-name=wlan0$/interface-name=ap0/; s/^channel=.*/channel=$CANAL/" "$T"
systemctl daemon-reload; systemctl enable --now lokab-ap0 || { note "ERREUR: interface"; defaire; note FINI; exit 1; }
nmcli connection reload; sleep 3

echo "2/3 Connexion a la Z21"
if ! nmcli -w 30 connection up Z21; then note "ERREUR: connexion a la Z21 (mot de passe ?)"; defaire; note FINI; exit 1; fi
note "wifi Z21 OK"
echo "3/3 Wi-Fi Trains"
if ! nmcli -w 30 connection up Trains; then note "ERREUR: les deux Wi-Fi ensemble"; defaire; note FINI; exit 1; fi
note "wifi Trains OK"
sudo -u lokab python3 /home/lokab/app/z21.py $Z21 | tee -a "$J"
note FINI
