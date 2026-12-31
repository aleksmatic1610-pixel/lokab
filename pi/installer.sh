#!/bin/bash
# Installe Lokab sur le Raspberry. Lancé une fois avec sudo ; peut être relancé sans risque.
set -u
[ "$(id -u)" = 0 ] || { echo "A lancer avec sudo"; exit 1; }
[ -f /home/lokab/app/serveur.py ] || { echo "ERREUR: application absente"; exit 1; }
mkdir -p /var/lib/lokab-installation; J=/var/lib/lokab-installation/etat; : >"$J"; chmod 644 "$J"
note() { echo "$1" | tee -a "$J"; }

# LOKAB_IMAGE=1 : premier demarrage de l'image publique, sans question ni Internet
MDP="${LOKAB_MDP:-}"; IMAGE="${LOKAB_IMAGE:-}"
if [ -n "$MDP" ]; then :; elif [ -f /etc/NetworkManager/system-connections/Trains.nmconnection ]; then echo "Le Wi-Fi du Raspberry existe deja : il n'est pas touche."; else
echo; echo "Choisis le mot de passe du Wi-Fi Trains (8 a 63 caracteres : lettres, chiffres, - _ . !)"
echo "Laisse vide pour creer le Wi-Fi plus tard. Rien ne s'affiche pendant la frappe."
while :; do
  read -rsp "Mot de passe du Wi-Fi : " MDP; echo
  [ -z "$MDP" ] && break
  [[ "$MDP" =~ ^[A-Za-z0-9_.!-]{8,63}$ ]] || { echo "Longueur ou caractere non accepte, recommence."; continue; }
  read -rsp "Encore une fois : " M2; echo
  [ "$MDP" = "$M2" ] && break
  echo "Les deux ne sont pas pareils, recommence."
done
fi

echo; echo "1/4 Application"
# adresse habituelle d'une Z21 ; se change dans la page Connexion
[ -f /home/lokab/donnees/z21.txt ] || { echo 192.168.0.111 >/home/lokab/donnees/z21.txt; chown lokab:lokab /home/lokab/donnees/z21.txt; }
cat >/etc/systemd/system/lokab.service <<'UNIT'
[Unit]
Description=Lokab, conduite des trains
After=network.target

[Service]
User=lokab
WorkingDirectory=/home/lokab/app
Environment=POSTE_ADRESSE=0.0.0.0
Environment=POSTE_LOCOS=/home/lokab/donnees/locos
ExecStart=/usr/bin/python3 /home/lokab/app/serveur.py 80 /home/lokab/donnees
Restart=always
RestartSec=2
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
NoNewPrivileges=yes
ProtectSystem=strict
ReadWritePaths=/home/lokab/donnees
InaccessiblePaths=/home/lokab/.ssh
PrivateTmp=yes

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload && systemctl enable lokab && systemctl restart lokab && sleep 2 && systemctl is-active --quiet lokab && note "app OK" || note "app ERREUR"
if [ -z "$IMAGE" ]; then
# seuls ces deux ordres passent sans mot de passe, pour les mises a jour de l'app
T=$(mktemp); echo 'lokab ALL=(root) NOPASSWD: /usr/bin/systemctl restart lokab, /usr/bin/systemctl reboot' >"$T"
visudo -cqf "$T" && install -m 440 -o root -g root "$T" /etc/sudoers.d/lokab && note "sudo limite OK" || note "sudo limite ERREUR"; rm -f "$T"
fi

echo "2/4 SSH sur le reseau local seulement (pas par l'adresse IPv6 publique)"
echo "AddressFamily inet" >/etc/ssh/sshd_config.d/10-lokab.conf
if [ -n "$IMAGE" ]; then note "ssh ferme, sauf fichier ssh sur la carte"; elif sshd -t; then systemctl restart ssh && note "ssh OK" || note "ssh ERREUR"; else rm -f /etc/ssh/sshd_config.d/10-lokab.conf; note "ssh ERREUR, inchange"; fi

echo "3/4 Wi-Fi Trains"
if [ -n "$MDP" ]; then
  mkdir -p /etc/NetworkManager/dnsmasq-shared.d
  echo "address=/lokab.local/10.42.0.1" >/etc/NetworkManager/dnsmasq-shared.d/lokab.conf
  F=/etc/NetworkManager/system-connections/Trains.nmconnection
  # image : directement sur ap0. Si Trains s'allumait d'abord sur wlan0, la puce pourrait refuser de creer ap0
  CARTE=wlan0; [ -n "$IMAGE" ] && CARTE=ap0
  ( umask 077; cat >"$F" <<NM
[connection]
id=Trains
type=wifi
interface-name=$CARTE
autoconnect=true

[wifi]
mode=ap
ssid=Trains
band=bg
channel=6

[wifi-security]
key-mgmt=wpa-psk
proto=rsn;
pairwise=ccmp;
group=ccmp;
psk=$MDP

[ipv4]
method=shared
address1=10.42.0.1/24

[ipv6]
method=disabled
NM
  )
  chmod 600 "$F"; rfkill unblock wifi; nmcli radio wifi on; nmcli connection reload; sleep 3
  [ -n "$IMAGE" ] || { nmcli connection up Trains && note "wifi OK" || note "wifi ERREUR"; }
else note "wifi plus tard"; fi
unset MDP M2

[ -n "$IMAGE" ] && exit 0
echo "4/4 Mise a jour du systeme, plusieurs minutes. Ne coupe pas le courant."
export DEBIAN_FRONTEND=noninteractive
apt-get update && apt-get -y -o Dpkg::Options::=--force-confold full-upgrade && note "mise a jour OK" || note "mise a jour ERREUR"
note "FINI"
