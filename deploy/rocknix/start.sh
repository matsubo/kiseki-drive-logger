#!/bin/bash
# Copyright (C) 2026 suisupokun. GPL-3.0-or-later with additional terms: see NOTICE.
# KISEKI's starter, outside the releases: no update rewrites it. It runs the release that is known to start, tries a
# new one, and goes back by itself: from a new one that does not draw, and from the running one if that ends twice
# before it draws (its files or its runtime are damaged). All that it knows is one line, kept twice (version.1, version.2):
#   <number> <running> <before> <on trial> <starts left> <how the last trial ended> <of which release> <SHA-256>
# The older one is written over in place and synced, so a power cut leaves the newer one, on FAT and exFAT as well.
# rocknix/dm_release.py reads and writes the same.
set -u
umask 077
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
cd -P "${BASH_SOURCE[0]%/*}" || exit 1
exec 5<. && flock -n 5 || exit 1
export KISEKI_HOME=$PWD
limit=90  # Seconds for a release on trial to draw.

sum() { printf '%s' "$*" | sha256sum | cut -c1-64; }
load() {
    local slot a b c d e f g h
    number=-1
    for slot in 1 2; do
        read -r a b c d e f g h 2>/dev/null <"version.$slot" || continue
        [[ $h == "$(sum "$a $b $c $d $e $f $g")" ]] && ((a > number)) || continue
        number=$a now=$b before=$c trial=$d left=$e how=$f about=$g newest=$slot
    done 2>/dev/null
    ((number >= 0))
}
save() {
    local line="$((number + 1)) $now $before $trial $left $how $about" slot=$((3 - newest))
    printf '%-511s\n' "$line $(sum "$line")" 1<>"version.$slot" && sync "version.$slot" && newest=$slot && ((++number))
}
end() { how=$1 about=$trial trial=- left=0; save || stuck=1; }
drawn() { [[ $(<started) == "$run" ]]; }
whole() {  # Every file of a release as listed, and its runtime.
    local image _
    [[ -f releases/$1/KISEKI.sh ]] && (
        cd "releases/$1" && sha256sum -c files.sha256 && { [[ ! -e runtime ]] || {
            read -r image _ <runtime; [[ $(sha256sum <"../../runtimes/$image.squashfs") == "$image "* ]]; }; }
    ) >/dev/null 2>&1
}
alive() { kill -0 "$app" 2>/dev/null; }

app= stop= stuck= status=1 misses=0
trap 'stop=1; [[ -n $app ]] && kill -TERM "$app" 2>/dev/null' TERM
while [[ -z $stop$stuck ]] && load; do
    run=$now again= KISEKI_TRIAL=
    rm -f leaving
    printf '%-64s\n' - 1<>started  # In place, and so by the app: its word needs no space on the card.
    if [[ $trial != - ]]; then  # Counted before it runs, so that no cut gives it another start.
        if ((left > 0)) && [[ -f releases/$trial/KISEKI.sh ]] && ((left--, 1)) && save; then run=$trial KISEKI_TRIAL=1; else end failed; fi
    fi
    set -m  # A process group of its own: all of a release that hangs can be ended.
    KISEKI_TRIAL=$KISEKI_TRIAL bash "releases/$run/KISEKI.sh" 5<&- &
    app=$!
    set +m
    if [[ -n $KISEKI_TRIAL ]]; then
        for ((i = 0; i < limit; i++)); do drawn || ! alive && break; sleep 1; done  # The clock may jump: not by it.
        if drawn && [[ $how == failed && $about == "$now" ]]; then  # The way back from the running one, begun below.
            now=$run before=- trial=- left=0; save || stuck=1
        elif drawn; then
            before=$now now=$run; end ok
        elif [[ -z $stop ]] && alive; then
            kill -TERM -- "-$app"
            for ((i = 0; i < 5; i++)); do alive && sleep 1; done
            kill -KILL -- "-$app" 2>/dev/null
            end hung; again=1
        fi
    fi
    while wait "$app"; status=$?; alive; do :; done  # A signal interrupts the wait.
    load || break
    [[ $trial == - && -z $again ]] || continue  # The app asked for an update, or the trial goes on.
    # The running one has drawn, was quit, or found the app running already (75): nothing is wrong with it.
    [[ -z $KISEKI_TRIAL$stop && $status != 0 && $status != 75 ]] && ! drawn && ((++misses <= 2)) || break
    if ((misses < 2)); then
        sleep 2
    else
        whole "$before" || break
        trial=$before left=2 how=failed about=$now
        save || break
    fi
done
exit "$status"
