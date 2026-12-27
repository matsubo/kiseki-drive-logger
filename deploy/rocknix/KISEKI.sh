#!/bin/bash
# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
# One release's entry. start.sh, outside the releases, runs it for ROCKNIX's boot and the PORTS menu.
set -eu
umask 077
export PATH=/usr/bin:/bin:/usr/sbin:/sbin:/storage/.local/bin
[[ $# == 0 && $(tr -d '\000' </proc/device-tree/model) == 'Anbernic RG40XX H' ]] || exit 1
cd -P "${BASH_SOURCE[0]%/*}"
home=${KISEKI_HOME-} trial=${KISEKI_TRIAL-}  # From start.sh. Without it the app cannot be updated from the handheld.
exec 9>/run/kiseki-live.lock
flock -n 9 || exit 75  # It runs already: for start.sh no fault of this release.
ulimit -c 0
display=(XDG_RUNTIME_DIR=/run/0-runtime-dir WAYLAND_DISPLAY=wayland-1)
# Anything that can stop the launch runs before the image goes up.
[[ -d /sys/module/rfcomm ]] || /usr/sbin/modprobe rfcomm
# Python with pygame and the Bluetooth packages: the runtime that this release names, an image that is mounted till
# the handheld is switched off, or the system's Python and what was once put beside it by hand.
python=/usr/bin/python3
packages=/storage/.config/drive-mode/bluetooth:/storage/.local/lib/python3.14/site-packages
if [[ -e runtime ]]; then
    read -r image _ <runtime
    runtime=/run/kiseki-${image:0:12}
    if [[ ! -e $runtime/bin/python3.14 ]]; then
        mkdir -p "$runtime"
        mount -t squashfs -o loop,ro,nosuid,nodev "../../runtimes/$image.squashfs" "$runtime"
    fi
    python=$runtime/bin/python3.14 packages=$runtime/site
fi
splash=rocknix/splash${trial:+-update}.png

# The app's stdout and stderr, timestamped, on TF1 for its owner only: app.log, then app.log.1 and
# app.log.2, each at most cap bytes. The app writes types and places there, never messages or values.
# The log never stops the launch: without the folder, the lines are dropped.
logs=/storage/.config/kiseki/logs
keep() {
    set +eu  # Nothing here may end the logger: the app would lose its stdout and stderr.
    exec 9>&-
    local LC_ALL=C cap=1048576 line stamp builtin= size=0
    mkdir -p "$logs" 2>/dev/null
    { exec 6>>"$logs/app.log"; } 2>/dev/null || exec 6>/dev/null
    [[ -f $logs/app.log ]] && size=$(wc -c <"$logs/app.log")
    printf -v stamp '%(%F %T)T' -1 2>/dev/null && builtin=1  # Bash 4.2 and later: no process per line.
    while IFS= read -r line || [[ -n $line ]]; do
        if [[ -n $builtin ]]; then
            printf -v stamp '%(%F %T)T' -1
        else
            stamp=$(date '+%F %T')
        fi
        line="$stamp $line"
        if (( size + ${#line} + 1 > cap )); then
            mv -f "$logs/app.log.1" "$logs/app.log.2" 2>/dev/null
            mv -f "$logs/app.log" "$logs/app.log.1" 2>/dev/null
            { exec 6>"$logs/app.log"; } 2>/dev/null || exec 6>/dev/null
            size=0
        fi
        printf '%s\n' "$line" >&6
        size=$(( size + ${#line} + 1 ))
    done
}
exec 7> >(keep)
trap '' PIPE  # Were the logger ever gone, a line for it must not end this launcher.
note() { echo "kiseki: $*" >&7 2>/dev/null || :; }

# One run of the app, in a subshell that execs Python: the viewer and its watcher are then the app's
# children, as the app expects.
# The opening image within a tenth of a second: Python and pygame take about a second more to put up
# the app's own window over it. exec makes the viewer the app's child; its first frame ends it.
# The viewer does not keep the launch lock, and no user configuration changes the image.
# A watcher bounds the image by the app: fd 8 stays open in Python only, so the watcher reads end
# of file once Python exits (an import failure, a crash) and ends the viewer. The app writes a line
# on fd 8 when it has ended the viewer itself; then the watcher leaves its PID alone.
run() {
    local viewer= watch=
    if [[ -x /usr/bin/swayimg ]]; then
        /usr/bin/env -i "${display[@]}" /usr/bin/swayimg --fullscreen --scale=real --config=info.mode=off \
            "$PWD/$splash" </dev/null >/dev/null 2>&1 7>&- 9>&- &
        viewer=$!
        exec 8> >(exec 7>&- 9>&- >/dev/null 2>&1; IFS= read -r _ || kill -9 "$viewer")
        watch=$!
    fi
    # Neither TF2 nor the working directory of the caller participates in imports.
    # Session destination and panel inhibition belong to the receiver engine.
    # -B reads the release's own bytecode (built for this Python) and never writes into the release.
    exec /usr/bin/env -i PATH="$PATH" HOME=/storage LANG=C.UTF-8 \
        KISEKI_HOME="$home" KISEKI_TRIAL="$trial" KISEKI_CONFIG_DIR=/storage/.config/kiseki KISEKI_SPLASH_PID="$viewer" \
        KISEKI_SPLASH_FD="${viewer:+8}" KISEKI_SPLASH_WATCH="$watch" \
        "${display[@]}" SDL_VIDEODRIVER=wayland \
        SDL_DYNAMIC_API=/usr/lib/libSDL2-2.0.so.0 \
        SDL_GAMECONTROLLERCONFIG_FILE=/usr/config/SDL-GameControllerDB/gamecontrollerdb.txt \
        PYGAME_HIDE_SUPPORT_PROMPT=1 MESA_SHADER_CACHE_DISABLE=true \
        PYTHONPATH="$PWD/rocknix:$PWD/src:$packages" \
        "$python" -B -P -s -S "$PWD/rocknix/drive_mode_ui.py" </dev/null >&7 2>&1 7>&-
}

# A run killed with the app leaves its OBD link behind: the `rfcomm -r connect 0 …` child holding
# /dev/rfcomm0, and the next run finds 「RFCOMM in use」. End this launcher's own rfcomm processes (its
# process group: the app's children), then release device 0 if it is still bound. Never a binding no
# rfcomm of ours held. (set -e holds here: a process already gone must not end the launcher.)
reap() {
    local mine pid comm group stat ours=
    { read -r _ _ _ _ mine _ </proc/$$/stat; } 2>/dev/null || return 0
    for stat in /proc/[0-9]*/stat; do
        { read -r pid comm _ _ group _ <"$stat"; } 2>/dev/null || continue
        if [[ $comm == '(rfcomm)' && $group == "$mine" ]]; then
            ours+=" $pid"
            kill -TERM "$pid" 2>/dev/null || :
        fi
    done
    [[ -n $ours ]] || return 0
    for _ in 1 2 3 4 5 6 7 8 9 10; do
        kill -0 $ours 2>/dev/null || break
        sleep .1
    done
    kill -KILL $ours 2>/dev/null || :
    if [[ -e /dev/rfcomm0 ]]; then
        rfcomm release 0 >/dev/null 2>&1 || :
    fi
    note "ended the OBD link the app left behind"
}

# A crash (any status but 0) starts the app again once. A recording he had started goes on in a
# new file (dm_open), and the file that was cut off is recovered by the app. A quit, and SIGTERM (passed on: the app saves and exits 0), never.
# Nor a stop for a deploy: whoever stops the app touches /run/kiseki-stop first, then closes the window,
# sends SIGTERM or, as a last resort, SIGKILL. This launcher keeps the launch lock in between, so no
# install (target.py takes the same lock) can run while it may start the app again.
# Nor before the app has drawn (started), where start.sh counts the starts, nor once it has handed over to a new release.
# Stopped for a deploy (the marker, used up) or by SIGTERM: said once, and no relaunch.
stopped() {
    if [[ -e /run/kiseki-stop ]]; then
        rm -f /run/kiseki-stop
        stopping=1
    fi
    [[ -n $stopping ]] || return 1
    note "stopped (status $status)"
}

app= stopping= relaunched=
rm -f /run/kiseki-stop  # Left from a stop that found no app.
# The app may have ended already (the 2 s before a relaunch): a failed kill must not end this trap.
trap 'stopping=1; [[ -n $app ]] && kill -TERM "$app" 2>/dev/null || :' TERM
while :; do
    note "starting ${PWD##*/}"
    run &
    app=$!
    while :; do
        wait "$app" && status=0 || status=$?
        kill -0 "$app" 2>/dev/null || break  # Ended. Still running: a signal interrupted the wait.
    done
    [[ $status == 0 ]] || reap
    stopped && break
    [[ $status == 0 || -n $relaunched ]] && break
    [[ -z $home || ! -e $home/leaving && $(<"$home/started") == "${PWD##*/}" ]] || break
    note "the app ended with status $status; starting it again"
    relaunched=1 trial= splash=rocknix/splash.png  # Accepted, or it would not have drawn.
    sleep 2
    stopped && break  # A deploy's stop, or SIGTERM, in the 2 s.
done
[[ -z $stopping ]] || exit 0  # start.sh starts nothing in its place.
exit "$status"
