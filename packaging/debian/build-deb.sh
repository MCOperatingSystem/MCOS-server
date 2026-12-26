#!/usr/bin/bash
# Builds MC OS Server's .deb (Debian, Ubuntu) into out/.  Usage: build-deb.sh VERSION
set -euo pipefail
version=$1
root=$(mktemp -d)
chmod 755 "$root"
packaging/install.sh "$root" "$version"
install -Dm644 LICENSE "$root/usr/share/doc/mcos-server/copyright"
mkdir -p "$root/DEBIAN"
cat > "$root/DEBIAN/control" <<CONTROL
Package: mcos-server
Version: $version-1
Architecture: all
Maintainer: MC OS <noreply@github.com>
Depends: python3, python3-pyqt6, systemd, openssl
Recommends: python3-pyqt6.qtwebengine
Section: games
Priority: optional
Homepage: https://github.com/MCOperatingSystem/MCOS-server
Description: Run Minecraft servers simply
 Make and run Minecraft servers (Vanilla, Paper, Fabric, NeoForge, Quilt):
 mods and plugins from Modrinth, players, backups, settings, console, and
 playing with friends over the internet through playit.gg.
CONTROL
mkdir -p out
dpkg-deb --root-owner-group --build "$root" "out/mcos-server_${version}-1_all.deb"
rm -rf "$root"
