#!/usr/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Builds MC OS Server's package for this system from this code (the MCOS Store's
# "Build from source", see mcos-build.json). Same steps as .github/workflows/build.yml.
# Needs MCOS_SYSTEM (rpm, deb or pacman), MCOS_VERSION and MCOS_OUT.
set -euo pipefail
root=$(cd "$(dirname -- "$0")/.." && pwd)
version=${MCOS_VERSION:?} out=${MCOS_OUT:?}
mkdir -p "$out"
out=$(cd "$out" && pwd)
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$root"
case ${MCOS_SYSTEM:?} in
    pacman)
        cp packaging/arch/PKGBUILD "$work/"
        sed -i "s/^pkgver=.*/pkgver=$version/" "$work/PKGBUILD"
        (cd "$work" && MCOS_SERVER_SRC="$root" makepkg --nodeps --noconfirm -f)
        cp "$work"/*.pkg.tar.zst "$out/" ;;
    rpm)
        mkdir -p "$work"/{SOURCES,SPECS,BUILD,RPMS,SRPMS}
        tar --exclude=./.git --exclude=./out --transform "s|^\.|mcos-server-$version|" \
            -czf "$work/SOURCES/mcos-server-$version.tar.gz" .
        rpmbuild -bb --define "_topdir $work" --define "app_version $version" packaging/mcos-server.spec
        cp "$work"/RPMS/noarch/*.rpm "$out/" ;;
    deb)
        packaging/debian/build-deb.sh "$version"
        cp out/mcos-server_"$version"-1_all.deb "$out/" ;;
    *) echo "unknown system: $MCOS_SYSTEM" >&2; exit 2 ;;
esac
ls -l "$out"
