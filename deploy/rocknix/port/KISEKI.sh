#!/bin/bash
# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
# KISEKI Drive Logger in the PORTS menu. The app lies in its home, where it updates itself. The folder beside this
# script only brings it there: the first time, when a newer version was unzipped over it or came by PortMaster, and
# to put back what is damaged there: when it was copied again, or the app did not draw the last time (started: -).
home=/storage/kiseki
port=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/kiseki
show() {  # An image over the menu, for as long as "$@" runs.
    local image=$port/rocknix/$1 viewer=
    shift
    if [[ -x /usr/bin/swayimg ]]; then
        XDG_RUNTIME_DIR=/run/0-runtime-dir WAYLAND_DISPLAY=wayland-1 /usr/bin/swayimg --fullscreen --scale=real \
            --config=info.mode=off "$image" </dev/null >/dev/null 2>&1 &
        viewer=$!
    fi
    "$@"
    local status=$?
    [[ -z $viewer ]] || kill -9 "$viewer" 2>/dev/null
    return $status
}
if [[ -e $port/files.sha256 ]] && {
    [[ $(sha256sum <"$port/files.sha256"; stat -c %Z "$port/files.sha256") != "$(cat "$home/port" 2>/dev/null)" ]] ||
    [[ $(head -c 1 "$home/started" 2>/dev/null) == - ]]; }; then
    show splash-install.png python3 -B "$port/rocknix/dm_install.py" "$port" >"$port/install.log" 2>&1
    case $? in
        0) ;;
        3) show splash-network.png sleep 20 ;;
        *) show splash-failed.png sleep 20 ;;
    esac
fi
[[ -e $home/start.sh ]] || exit 1
exec bash "$home/start.sh"
