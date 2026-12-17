#!/bin/sh

PATH="${LG_E8_PATH_PREFIX:+$LG_E8_PATH_PREFIX:}/sbin:/usr/sbin:/bin:/usr/bin:$PATH"

BASE=${LG_E8_BASE:-/home/root/lg-e8-hgig}
PROC=${LG_E8_PROC:-/proc}
MOUNTINFO=${LG_E8_MOUNTINFO:-/proc/self/mountinfo}
MANIFEST=$BASE/mounts.manifest
LOG=$BASE/startup.log
PENDING=$BASE/.apply-pending
DISABLED=$BASE/.disabled
CR=$(printf '\r')
BIN=
TARGET=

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

file_hash() {
    sha256sum "$1" 2>/dev/null | awk '{print $1}'
}

is_bound() {
    grep -F " $1 $2 " "$MOUNTINFO" >/dev/null 2>&1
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

load_manifest() {
    BIN=
    TARGET=
    tvservice=0
    ui=0
    lines=0
    seen_rel=
    seen_dst=
    [ -n "$(tail -c 1 "$MANIFEST")" ] && return 1
    while IFS='|' read -r kind rel dst extra || [ -n "$kind" ]; do
        lines=$((lines + 1))
        case "$kind$rel$dst$extra" in
            *"$CR"*) return 1 ;;
        esac
        [ -z "$extra" ] || return 1
        [ -n "$rel" ] || return 1
        [ "${rel#/}" = "$rel" ] || return 1
        [ -n "$dst" ] || return 1
        [ "${dst#/}" = "$dst" ] && return 1
        case "$seen_rel|" in
            *"|$rel|"*) return 1 ;;
        esac
        case "$seen_dst|" in
            *"|$dst|"*) return 1 ;;
        esac
        seen_rel="$seen_rel|$rel"
        seen_dst="$seen_dst|$dst"
        case "$kind" in
            tvservice)
                tvservice=$((tvservice + 1))
                [ "$tvservice" -eq 1 ] || return 1
                BIN=$BASE/$rel
                TARGET=$dst
                ;;
            ui) ui=$((ui + 1)) ;;
            *) return 1 ;;
        esac
    done < "$MANIFEST"
    [ "$tvservice" -eq 1 ] && [ "$ui" -eq 6 ] && [ "$lines" -eq 7 ]
}

bind_ui() {
    while IFS='|' read -r kind rel dst; do
        [ "$kind" = "ui" ] || continue
        bind_file "$BASE/$rel" "$dst" || return 1
    done < "$MANIFEST"
    return 0
}

unbind_ui() {
    while IFS='|' read -r kind rel dst; do
        [ "$kind" = "ui" ] || continue
        unbind_file "$BASE/$rel" "$dst"
    done
}

pair_ok_all() {
    while IFS='|' read -r kind rel dst; do
        pair_ok "$BASE/$rel" "$dst" || return 1
    done < "$MANIFEST"
    return 0
}

pair_ok() {
    is_bound "$1" "$2" || return 1
    [ "$(file_hash "$1")" = "$(file_hash "$2")" ]
}

find_tvpid() {
    for p in "$PROC"/[0-9]*; do
        if [ "$(readlink "$p/exe" 2>/dev/null)" = "$TARGET" ]; then
            echo "${p##*/}"
            return 0
        fi
    done
    return 1
}

is_patched_running() {
    pid=$(find_tvpid) || return 1
    grep -q '^01510000-' "$PROC/$pid/maps" 2>/dev/null
}

active_complete() {
    [ -f "$MANIFEST" ] || return 1
    load_manifest || return 1
    [ -f "$BIN" ] || return 1
    pair_ok_all || return 1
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
    n=0
    while find_tvpid >/dev/null 2>&1; do
        [ "$n" -ge 20 ] && return 1
        sleep 1
        n=$((n + 1))
    done
    sleep 6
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

[ -f "$MANIFEST" ] || { log "missing $MANIFEST"; exit 0; }
if ! load_manifest; then
    log "invalid manifest $MANIFEST"
    exit 0
fi

for file in "$BIN" "$BASE/tvservice.sha256" "$BASE/startup.sh"; do
    if [ ! -f "$file" ]; then
        log "missing $file"
        exit 0
    fi
done
while IFS='|' read -r kind rel dst; do
    [ "$kind" = "ui" ] || continue
    if [ ! -f "$BASE/$rel" ]; then
        log "missing $BASE/$rel"
        exit 0
    fi
done < "$MANIFEST"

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
