# assemble <dossier> : l'app complete, telle qu'elle tourne sur le Raspberry. Seule liste de ses fichiers.
assemble() {
  local r; r="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  mkdir -p "$1/maquette"
  cp -X "$r"/{serveur,reseau,z21,parc,acces,wifi,maj,journal,console}.py "$r"/{version,depot}.txt "$1/"
  cp -X "$r"/pi/{wifi_root,maj_root}.py "$r"/pi/{installer,installer_wifi,installer_maj,relier_z21,ap0}.sh "$r/pi/cle-publique.pem" "$1/"
  cp -RX "$r/pi/polices" "$1/maquette/polices"
  # sans Internet, les polices viennent du Raspberry
  sed 's#https://fonts.googleapis.com/css2?[^"]*#polices/polices.css#' "$r/maquette/index.html" >"$1/maquette/index.html"
  grep -q 'href="polices/polices.css"' "$1/maquette/index.html" && ! grep -q 'fonts.googleapis' "$1/maquette/index.html"
}
