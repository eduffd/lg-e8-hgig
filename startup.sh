#!/bin/sh

PATH=/sbin:/usr/sbin:/bin:/usr/bin:$PATH

BASE=/home/root/lg-e8-hgig
UI=$BASE/ui
BIN=$BASE/tvservice_patched
TARGET=/mnt/lg/tvservice/lgapp/tvservice
SETTINGS_APP=/usr/palm/applications/com.palm.app.settings
LOG=$BASE/startup.log
PENDING=$BASE/.apply-pending
DISABLED=$BASE/.disabled

log() {
    printf '%s %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "$LOG"
}

rotate_log() {
    [ -f "$LOG" ] || return 0
    [ "$(wc -c < "$LOG")" -le 65536 ] && return 0
    tail -n 200 "$LOG" > "$LOG.tmp" && mv -f "$LOG.tmp" "$LOG"
}

finish_disabled() {
    rm -f "$PENDING"
    : > "$DISABLED"
    sync
    log "disabled: $*"
    exit 0
}

finish_ok() {
    rm -f "$PENDING"
    sync
    log "applied"
    exit 0
}

luna_call() {
    uri=$1
    payload=$2
    wait_time=${3:-3}
    tmp="/tmp/lg-e8-hgig-luna.$$"
    rm -f "$tmp"
    luna-send -n 1 -w $((wait_time * 1000)) -f "$uri" "$payload" > "$tmp" 2>&1 &
    child=$!
    n=0
    while [ "$n" -lt "$wait_time" ]; do
        [ -s "$tmp" ] && break
        sleep 1
        n=$((n + 1))
    done
    kill "$child" 2>/dev/null
    cat "$tmp" 2>/dev/null
    rm -f "$tmp"
}

luna_until() {
    uri=$1
    payload=$2
    pattern=$3
    attempts=${4:-6}
    n=0
    while [ "$n" -lt "$attempts" ]; do
        out=$(luna_call "$uri" "$payload" 3)
        printf '%s' "$out" | grep -q "$pattern" && return 0
        sleep 1
        n=$((n + 1))
    done
    return 1
}

foreground_app() {
    luna_call luna://com.webos.applicationManager/getForegroundAppInfo '{}' 3 |
        sed -n 's/.*"appId"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' |
        head -n 1
}

settings_input() {
    luna_call luna://com.webos.settingsservice/getSystemSettings '{"category":"picture","keys":["pictureMode"]}' 3 |
        sed -n 's/.*"input"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' |
        head -n 1
}

file_hash() {
    sha256sum "$1" 2>/dev/null | awk '{print $1}'
}

is_bound() {
    grep -F " $1 $2 " /proc/self/mountinfo >/dev/null 2>&1
}

bind_file() {
    src=$1
    dst=$2
    if is_bound "$src" "$dst"; then
        [ "$(file_hash "$src")" = "$(file_hash "$dst")" ] && return 0
        umount "$dst" 2>/dev/null || return 1
    fi
    mount --bind "$src" "$dst"
}

unbind_file() {
    is_bound "$1" "$2" && umount "$2" 2>/dev/null
    return 0
}

bind_ui() {
    bind_file "$UI/description.json" /etc/palm/description.json || return 1
    bind_file "$UI/description.bson" /etc/palm/description.bson || return 1
    bind_file "$UI/override.json" /etc/palm/override.json || return 1
    bind_file "$UI/override.bson" /etc/palm/override.bson || return 1
    bind_file "$UI/main.js" "$SETTINGS_APP/main.js" || return 1
    bind_file "$UI/appinfo.json" "$SETTINGS_APP/appinfo.json" || return 1
    return 0
}

unbind_ui() {
    unbind_file "$UI/appinfo.json" "$SETTINGS_APP/appinfo.json"
    unbind_file "$UI/main.js" "$SETTINGS_APP/main.js"
    unbind_file "$UI/override.bson" /etc/palm/override.bson
    unbind_file "$UI/override.json" /etc/palm/override.json
    unbind_file "$UI/description.bson" /etc/palm/description.bson
    unbind_file "$UI/description.json" /etc/palm/description.json
}

pair_ok() {
    is_bound "$1" "$2" || return 1
    [ "$(file_hash "$1")" = "$(file_hash "$2")" ]
}

find_tvpid() {
    for p in /proc/[0-9]*; do
        if [ "$(readlink "$p/exe" 2>/dev/null)" = "$TARGET" ]; then
            echo "${p#/proc/}"
            return 0
        fi
    done
    return 1
}

is_patched_running() {
    pid=$(find_tvpid) || return 1
    grep -q '^01510000-' "/proc/$pid/maps" 2>/dev/null
}

active_complete() {
    [ -f "$BIN" ] || return 1
    pair_ok "$BIN" "$TARGET" || return 1
    pair_ok "$UI/description.json" /etc/palm/description.json || return 1
    pair_ok "$UI/description.bson" /etc/palm/description.bson || return 1
    pair_ok "$UI/override.json" /etc/palm/override.json || return 1
    pair_ok "$UI/override.bson" /etc/palm/override.bson || return 1
    pair_ok "$UI/main.js" "$SETTINGS_APP/main.js" || return 1
    pair_ok "$UI/appinfo.json" "$SETTINGS_APP/appinfo.json" || return 1
    is_patched_running
}

restart_tvservice() {
    log "stopping tvservice"
    initctl stop tvservice DEBUG_STATUS=0 >/dev/null 2>&1
    n=0
    while initctl status tvservice 2>/dev/null | grep -q 'start/running'; do
        [ "$n" -ge 20 ] && return 1
        sleep 1
        n=$((n + 1))
    done
    log "starting tvservice"
    initctl start tvservice DEBUG_STATUS=0 >/dev/null 2>&1 || return 1
    n=0
    while [ "$n" -lt 30 ]; do
        if is_patched_running; then
            log "tvservice running pid=$(find_tvpid)"
            return 0
        fi
        sleep 1
        n=$((n + 1))
    done
    return 1
}

restore_foreground() {
    original=$1
    [ -n "$original" ] || return 0
    [ "$original" = "com.webos.app.home" ] && return 0
    current=$(foreground_app)
    if [ "$current" != "$original" ]; then
        luna_call luna://com.webos.applicationManager/launch "{\"id\":\"$original\"}" 3 >/dev/null
        sleep 3
    fi
    case "$original" in
        com.webos.app.hdmi*)
            want=${original#com.webos.app.}
            input=$(settings_input)
            if [ -n "$input" ] && [ "$input" != "$want" ]; then
                luna_call luna://com.webos.applicationManager/closeByAppId "{\"id\":\"$original\"}" 3 >/dev/null
                sleep 1
                luna_call luna://com.webos.applicationManager/launch "{\"id\":\"$original\"}" 3 >/dev/null
                sleep 3
            fi
            ;;
    esac
    return 0
}

if [ ! -d "$BASE" ]; then
    exit 0
fi

rotate_log
log "start"

[ -f "$DISABLED" ] && exit 0

command -v initctl >/dev/null 2>&1 || exit 0
command -v luna-send >/dev/null 2>&1 || exit 0

if active_complete; then
    rm -f "$PENDING"
    log "already active"
    exit 0
fi

if [ -f "$PENDING" ]; then
    finish_disabled "previous boot did not finish"
fi

for file in "$BIN" "$BASE/tvservice.sha256" "$BASE/startup.sh" \
    "$UI/description.json" "$UI/description.bson" \
    "$UI/override.json" "$UI/override.bson" \
    "$UI/main.js" "$UI/appinfo.json"; do
    if [ ! -f "$file" ]; then
        log "missing $file"
        exit 0
    fi
done

[ -x "$BIN" ] || chmod 755 "$BIN" 2>/dev/null
[ -x "$BIN" ] || { log "tvservice is not executable"; exit 0; }

expected=$(tr -d ' \r\n' < "$BASE/tvservice.sha256")
actual=$(file_hash "$BIN")
if [ -z "$expected" ] || [ "$actual" != "$expected" ]; then
    log "tvservice hash mismatch"
    exit 0
fi

printf '%s\n' "$(date '+%Y-%m-%d %H:%M:%S')" > "$PENDING"
sync

original_fg=$(foreground_app)
log "foreground=$original_fg"

log "binding settings files"
if ! bind_ui; then
    unbind_ui
    finish_disabled "UI bind mount failed"
fi

log "binding tvservice"
if ! bind_file "$BIN" "$TARGET"; then
    unbind_ui
    finish_disabled "tvservice bind mount failed"
fi

if ! restart_tvservice; then
    log "patched tvservice failed to start; restoring stock"
    unbind_file "$BIN" "$TARGET"
    initctl start tvservice DEBUG_STATUS=0 >/dev/null 2>&1
    unbind_ui
    finish_disabled "tvservice restart failed"
fi

log "restarting SettingsService"
initctl restart SettingsService >/dev/null 2>&1
luna_until luna://com.webos.settingsservice/getSystemSettings '{"category":"picture","keys":["pictureMode"]}' '"returnValue".*true' 6 || log "SettingsService not responding"

log "restarting sam"
initctl restart sam >/dev/null 2>&1
luna_until luna://com.webos.applicationManager/getForegroundAppInfo '{}' '"returnValue".*true' 8 || log "sam not responding"

log "restoring foreground"
restore_foreground "$original_fg"

sleep 2
if ! is_patched_running; then
    log "tvservice stopped after restart"
    unbind_file "$BIN" "$TARGET"
    unbind_ui
    finish_disabled "tvservice did not stay running"
fi

finish_ok
