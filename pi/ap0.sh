# Deuxieme interface Wi-Fi, sur la meme puce : ap0 emet "Trains", wlan0 reste libre pour la centrale. Appele par relier_z21.sh et par l'image.
cat >/etc/systemd/system/lokab-ap0.service <<'UNIT'
[Unit]
Description=Lokab, interface du Wi-Fi Trains
BindsTo=sys-subsystem-net-devices-wlan0.device
After=sys-subsystem-net-devices-wlan0.device
Before=NetworkManager.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/bin/sh -c '/usr/sbin/iw dev ap0 info >/dev/null 2>&1 || /usr/sbin/iw dev wlan0 interface add ap0 type __ap'
ExecStart=/bin/sh -c '/usr/sbin/ip link set dev ap0 address "$(sed "s/^../06/" /sys/class/net/wlan0/address)"'

[Install]
WantedBy=multi-user.target
UNIT
# chaque carte reseau ne repond que pour sa propre adresse
printf 'net.ipv4.conf.all.arp_ignore=1\nnet.ipv4.conf.all.arp_announce=2\n' >/etc/sysctl.d/90-lokab.conf
sysctl -q -p /etc/sysctl.d/90-lokab.conf
