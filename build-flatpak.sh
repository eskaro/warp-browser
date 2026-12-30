#!/bin/sh
# Сборка Flatpak WARP Browser. Нужны: flatpak, flatpak-builder
# NixOS: services.flatpak.enable = true;  и  nix-shell -p flatpak-builder appstream
set -e
cd "$(dirname "$0")"
V=$(sed -n "s/^runtime-version: '\([0-9.]*\)'.*/\1/p" flatpak/dev.warp.Browser.yml)
flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
flatpak install --user -y flathub "org.gnome.Platform//$V" "org.gnome.Sdk//$V"
flatpak-builder --user --force-clean --disable-rofiles-fuse --install --repo=repo build-dir flatpak/dev.warp.Browser.yml
flatpak build-bundle repo warp-browser.flatpak dev.warp.Browser
echo
echo "Готово. Запуск:            flatpak run dev.warp.Browser"
echo "Файл для других компьютеров: $(pwd)/warp-browser.flatpak"
echo "Установка у друга:          flatpak install --user warp-browser.flatpak"
