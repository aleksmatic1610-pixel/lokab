# Lokab

Drive your model trains from any phone, tablet or computer, with a Raspberry Pi 4 and a Roco/Fleischmann Z21 command station. *(Français plus bas.)*

- Works without Internet: the Raspberry Pi emits its own Wi-Fi, and joins the one of the command station.
- Nothing to install on phones: Lokab is a web page.
- Several people at once: guests drive too, but only admins change locos and settings.
- Loco park with photos and functions, CV reading and writing, driving desks for steam, diesel, electric and high-speed trains.
- 9 languages, Serbian in both scripts. English by default.

## Install

> The ready-made SD card image: [**lokab-os-1.0.1.img.xz**](https://github.com/aleksmatic1610-pixel/lokab/releases/download/v1.0.5/lokab-os-1.0.1.img.xz). Then update from the app.

1. Download [`lokab-os-1.0.1.img.xz`](https://github.com/aleksmatic1610-pixel/lokab/releases/download/v1.0.5/lokab-os-1.0.1.img.xz).
2. Write it to an SD card (8 GB or more) with [Raspberry Pi Imager](https://www.raspberrypi.com/software/), "Use custom". Do **not** apply OS customisation.
3. Put the card in the Raspberry Pi 4 and plug it in. The first start takes a few minutes.
4. On your phone, join the Wi-Fi `Trains`, password `12345678`, then open <http://lokab.local>.
5. Type your name and choose a code: the first person becomes the admin.
6. In **Connection**, choose the Wi-Fi of your command station.

**Change the password of the `Trains` Wi-Fi right away**, in **Connection**: it is written here, so everybody knows it. The same goes for the keyboard login, `lokab` / `Trains` (change it with `passwd`). SSH is closed by default. An admin can also open a **Console** in the menu: it asks for the same `lokab` password, then `sudo` and `apt` work as usual (`apt` needs the Raspberry plugged into your router).

Do not open Lokab to the Internet (no port forwarding on your router). It is made for your home network.

## Update

Open **Update** in the menu.

- *Over the Internet*: plug the Raspberry into your router. It only looks for an update when you press the button.
- *With a file*: download `lokab.maj` from the **Releases** page on your phone and choose it in the page.

Every update is signed (Ed25519) and checked before anything is opened. If the new version does not start, the old one comes back by itself. Your locos, accounts and settings are kept. This updates Lokab, not the Raspberry Pi system underneath.

## What was tested

Driven on a real layout with a **Z21 START** and a Raspberry Pi 4. The other stations that speak the Z21 LAN protocol have not been tried. The ready-made image has been started on a real Raspberry Pi 4.

## Change it

The code is in Python (standard library only) and one HTML page, with no build step. Comments are in French.

| File | Role |
| --- | --- |
| `serveur.py` | web server, rights, live updates |
| `z21.py` | Z21 LAN protocol |
| `parc.py`, `acces.py` | loco park, accounts |
| `wifi.py`, `reseau.py` | Wi-Fi, home network, certificate |
| `maj.py`, `pi/maj_root.py` | updates |
| `maquette/index.html` | the whole page |
| `traductions/` | texts: edit `plus.json`, then run `python3 traductions/langues.py` |
| `pi/image/fabriquer.sh` | builds the SD card image on a Mac |
| `outils/publier.sh` | builds and signs an update |

To send your own changes to your own Raspberry with the **Update** page, create your own key and replace `pi/cle-publique.pem`; otherwise it refuses them.

---

# Lokab, en français

Conduis tes trains miniatures depuis un téléphone, une tablette ou un ordinateur, avec un Raspberry Pi 4 et une centrale Z21.

> L'image prête à flasher : [**lokab-os-1.0.1.img.xz**](https://github.com/aleksmatic1610-pixel/lokab/releases/download/v1.0.5/lokab-os-1.0.1.img.xz). Ensuite, mets à jour depuis l'app.

1. Télécharge [`lokab-os-1.0.1.img.xz`](https://github.com/aleksmatic1610-pixel/lokab/releases/download/v1.0.5/lokab-os-1.0.1.img.xz) et écris-le sur une carte SD (8 Go ou plus) avec Raspberry Pi Imager, sans personnalisation.
2. Mets la carte dans le Raspberry Pi 4 et branche-le. Le premier démarrage prend quelques minutes.
3. Sur ton téléphone, rejoins le Wi-Fi `Trains`, mot de passe `12345678`, puis ouvre <http://lokab.local>. La langue se choisit en haut de la page.
4. Écris ton nom et choisis un code : la première personne devient l'admin.
5. Page **Connexion** : choisis le Wi-Fi de ta centrale. **Change tout de suite le mot de passe du Wi-Fi `Trains`**, il est connu de tous.

Pour mettre à jour : menu, **Mise à jour**, par Internet ou avec un fichier. Chaque mise à jour est signée ; si la nouvelle version ne démarre pas, l'ancienne revient toute seule.

## Licence

The code is visible, but Lokab is not open source ([LICENSE](LICENSE)).

- **Yes:** use it and change it for yourself, at home or in your club, and propose your changes here.
- **No**, without permission: republish it, share it or sell it, changed or not. Share the link to this page instead.

En français : tu peux utiliser et modifier Lokab pour toi. Tu ne peux ni le republier, ni le partager, ni le vendre, même modifié, sans accord. Partage plutôt le lien de cette page.

## Credits

Barlow fonts, by the Barlow Project Authors, under the SIL Open Font License ([pi/polices/ofl.txt](pi/polices/ofl.txt)). Z21, Roco and Fleischmann are trademarks of their owner; Lokab is not affiliated with them.
