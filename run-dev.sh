#!/bin/sh
# Запуск без Flatpak для разработки (нужны python-gobject, gtk4, libadwaita, webkitgtk_6_0).
cd "$(dirname "$0")/src" && exec python3 -m warp.main "$@"
