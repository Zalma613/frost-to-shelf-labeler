#!/usr/bin/env bash
# Használat: installer/linux/build_deb.sh <verzió>   (a PyInstaller dist/FrostToShelf mappájából)
set -euo pipefail
VER="$1"
T="$(mktemp -d)/frost-to-shelf_${VER}_amd64"
mkdir -p "$T/DEBIAN" "$T/opt/frost-to-shelf" "$T/usr/bin" "$T/usr/share/applications" "$T/usr/share/icons/hicolor/256x256/apps"
cp -a dist/FrostToShelf/. "$T/opt/frost-to-shelf/"
ln -s /opt/frost-to-shelf/FrostToShelf "$T/usr/bin/frost-to-shelf"
cp installer/linux/frost-to-shelf.desktop "$T/usr/share/applications/"
cp installer/app.png "$T/usr/share/icons/hicolor/256x256/apps/frost-to-shelf.png"
cat > "$T/DEBIAN/control" <<CTL
Package: frost-to-shelf
Version: ${VER}
Section: utils
Priority: optional
Architecture: amd64
Depends: libc6 (>= 2.31)
Maintainer: Fresh Corner <noreply@users.noreply.github.com>
Description: Fresh Corner kiolvasztás- és HACCP-napló
 Böngészőből használható alkalmazás kiolvasztások rögzítésére, matricanyomtatásra
 és havi HACCP-napló vezetésére. A program a saját Pythonját tartalmazza.
 Az adatok a ~/.local/share/FrostToShelf mappába kerülnek.
CTL
mkdir -p dist-installer
dpkg-deb --root-owner-group -b "$T" "dist-installer/FrostToShelf-${VER}-amd64.deb"
