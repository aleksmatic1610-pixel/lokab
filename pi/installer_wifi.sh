#!/bin/bash
# Permet a la page Connexion de chercher et relier le Wi-Fi de la centrale. A lancer avec sudo ; "retirer" l'enleve.
set -u
[ "$(id -u)" = 0 ] || { echo "A lancer avec sudo"; exit 1; }
U=/etc/systemd/system; P=/usr/local/lib/lokab
if [ "${1:-}" = retirer ]; then
  systemctl disable --now lokab-wifi.socket; rm -f "$U/lokab-wifi.socket" "$U/lokab-wifi@.service" "$P/wifi.py"; systemctl daemon-reload; echo RETIRE; exit 0
fi
[ -n "${LOKAB_IMAGE:-}" ] || systemctl is-active --quiet lokab-ap0 || { echo "ERREUR: lance d'abord relier_z21.sh"; exit 1; }
install -d -m 755 -o root -g root "$P"
install -m 755 -o root -g root /home/lokab/app/wifi_root.py "$P/wifi.py"
cat >"$U/lokab-wifi.socket" <<'UNIT'
[Unit]
Description=Lokab, demandes de Wi-Fi

[Socket]
ListenStream=/run/lokab-wifi.sock
SocketUser=lokab
SocketGroup=lokab
SocketMode=0600
Accept=yes
MaxConnections=4

[Install]
WantedBy=sockets.target
UNIT
cat >"$U/lokab-wifi@.service" <<'UNIT'
[Unit]
Description=Lokab, une demande de Wi-Fi
After=NetworkManager.service

[Service]
ExecStart=/usr/bin/python3 -I /usr/local/lib/lokab/wifi.py
ExecStopPost=-/usr/bin/python3 -I /usr/local/lib/lokab/wifi.py secours
StandardInput=socket
StandardOutput=socket
StandardError=journal
RuntimeMaxSec=240
TimeoutStopSec=120
StateDirectory=lokab-wifi
StateDirectoryMode=0700
NoNewPrivileges=yes
ProtectSystem=strict
ReadWritePaths=/etc/NetworkManager/system-connections
ProtectHome=yes
PrivateTmp=yes
ProtectKernelModules=yes
ProtectKernelTunables=yes
RestrictAddressFamilies=AF_UNIX AF_NETLINK
UNIT
systemctl daemon-reload; systemctl enable --now lokab-wifi.socket || { echo ERREUR; exit 1; }
systemctl restart lokab-wifi.socket
echo "WIFI PRET"
