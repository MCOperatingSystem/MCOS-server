#!/usr/bin/bash
# Puts MC OS Server's files under DESTDIR (shared by the .rpm, .deb and Arch builds).
#   install.sh DESTDIR VERSION
set -euo pipefail
dest=$1 version=$2
src=$(cd "$(dirname "$0")/.." && pwd)
install -Dm755 "$src/src/mcos-server" "$dest/usr/bin/mcos-server"
install -dm755 "$dest/usr/lib/mcos-server/mcos_server"
install -m644 "$src"/src/mcos_server/*.py "$dest/usr/lib/mcos-server/mcos_server/"
install -dm755 "$dest/usr/lib/systemd/user"
install -m644 "$src"/data/systemd/* "$dest/usr/lib/systemd/user/"
install -Dm644 "$src/data/mcos-server.desktop" "$dest/usr/share/applications/mcos-server.desktop"
install -Dm644 "$src/data/mcos-server.svg" "$dest/usr/share/icons/hicolor/scalable/apps/mcos-server.svg"
install -dm755 "$dest/usr/share/mcos-server"
echo "$version" > "$dest/usr/share/mcos-server/version"
