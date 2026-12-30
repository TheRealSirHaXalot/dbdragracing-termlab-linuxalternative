#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
set -eu
if [ "$(id -u)" -eq 0 ]; then
    echo 'Run this desktop installer as the logged-in user, without sudo.' >&2
    exit 1
fi
app_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
if [ "$app_root" != "$HOME/dbdrag-racing" ]; then
    echo 'The desktop service expects the application in ~/dbdrag-racing.' >&2
    exit 1
fi
user_config_root=${XDG_CONFIG_HOME:-"$HOME/.config"}
user_data_root=${XDG_DATA_HOME:-"$HOME/.local/share"}
settings_source=
if [ "$#" -gt 0 ]; then
    if [ "$#" -ne 2 ] || [ "$1" != '--import-settings' ] || [ ! -d "$2" ]; then
        echo 'Usage: ./packaging/install-user.sh [--import-settings DIRECTORY]' >&2
        exit 1
    fi
    settings_source=$(CDPATH= cd -- "$2" && pwd)
    for settings_file in sensors.json competition.json; do
        if [ -f "$settings_source/$settings_file" ] && [ -e "$user_config_root/dbdrag-racing/$settings_file" ]; then
            echo "Settings already exist: $user_config_root/dbdrag-racing/$settings_file" >&2
            exit 1
        fi
    done
fi
make -C "$app_root"
install -d -m 755 "$user_config_root/systemd/user" "$user_data_root/applications" "$user_config_root/dbdrag-racing"
install -m 644 "$app_root/packaging/dbdrag-racing.service" "$user_config_root/systemd/user/dbdrag-racing.service"
install -m 644 "$app_root/packaging/dbdrag-racing.desktop" "$user_data_root/applications/dbdrag-racing.desktop"
for icon_size in 16 24 32 48 64 128 256 512; do
    icon_directory="$user_data_root/icons/hicolor/${icon_size}x${icon_size}/apps"
    install -d -m 755 "$icon_directory"
    install -m 644 "$app_root/assets/icons/dbdrag-racing-${icon_size}.png" "$icon_directory/dbdrag-racing.png"
done
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -f -t "$user_data_root/icons/hicolor" || true
fi
install -d -m 755 "$user_data_root/backgrounds/dbdrag-racing"
for wallpaper in pulse velocity resonance; do
    install -m 644 "$app_root/assets/wallpapers/$wallpaper.png" "$user_data_root/backgrounds/dbdrag-racing/$wallpaper.png"
done
if [ -n "$settings_source" ]; then
    for settings_file in sensors.json competition.json; do
        if [ -f "$settings_source/$settings_file" ]; then
            install -m 600 "$settings_source/$settings_file" "$user_config_root/dbdrag-racing/$settings_file"
        fi
    done
fi
systemctl --user daemon-reload
systemctl --user enable --now dbdrag-racing.service
