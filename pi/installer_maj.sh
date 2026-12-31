#!/bin/bash
# Permet a la page « Mise a jour » d'installer les versions signees de Lokab. A lancer avec sudo ; "retirer" l'enleve.
set -u
[ "$(id -u)" = 0 ] || { echo "A lancer avec sudo"; exit 1; }
U=/etc/systemd/system; P=/usr/local/lib/lokab; A="$(dirname "$(readlink -f "$0")")"
if [ "${1:-}" = retirer ]; then
  systemctl disable --now lokab-maj.socket lokab-maj-secours.service; rm -f "$U"/lokab-maj*.s* "$P/maj.py" "$P/cle-publique.pem"; systemctl daemon-reload; echo RETIRE; exit 0
fi
install -d -m 755 -o root -g root "$P"
install -m 755 -o root -g root "$A/maj_root.py" "$P/maj.py"
install -m 644 -o root -g root "$A/cle-publique.pem" "$P/cle-publique.pem"
cat >"$U/lokab-maj.socket" <<'UNIT'
[Unit]
Description=Lokab, demandes de mise a jour

[Socket]
ListenStream=/run/lokab-maj.sock
SocketUser=lokab
SocketGroup=lokab
SocketMode=0600
Accept=yes
MaxConnections=4

[Install]
WantedBy=sockets.target
UNIT
DROITS='StateDirectory=lokab-maj
StateDirectoryMode=0700
NoNewPrivileges=yes
ProtectSystem=strict
ReadWritePaths=/home/lokab /usr/local/lib/lokab
InaccessiblePaths=-/home/lokab/.ssh
PrivateTmp=yes
ProtectKernelModules=yes
ProtectKernelTunables=yes
RestrictAddressFamilies=AF_UNIX AF_INET'
cat >"$U/lokab-maj@.service" <<UNIT
[Unit]
Description=Lokab, une mise a jour

[Service]
ExecStart=/usr/bin/python3 -I $P/maj.py
StandardInput=socket
StandardOutput=socket
StandardError=journal
RuntimeMaxSec=400
$DROITS
UNIT
cat >"$U/lokab-maj-secours.service" <<UNIT
[Unit]
Description=Lokab, fin d'une mise a jour coupee par une panne de courant
After=lokab.service
ConditionPathExists=/var/lib/lokab-maj/en-cours

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -I $P/maj.py secours
$DROITS

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload; systemctl enable lokab-maj-secours.service; systemctl enable --now lokab-maj.socket || { echo ERREUR; exit 1; }
systemctl restart lokab-maj.socket
echo "MISE A JOUR PRETE"
