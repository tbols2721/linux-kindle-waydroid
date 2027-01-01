#!/usr/bin/env bash
set -euo pipefail
umask 077

case ${1:-} in
    ""|--reopen) android_action=(app launch com.amazon.kindle) ;;
    --setup) android_action=(show-full-ui) ;;
    *) echo "Usage: $0 [--setup|--reopen]" >&2; exit 2 ;;
esac

runtime="${XDG_RUNTIME_DIR:?}/kindle-reader"
project=$(dirname "$(realpath "$0")")
install -d -m 700 "$runtime"
exec 9>"$runtime/launcher.lock"
active_display() {
    timeout -k 1 3 waydroid status | awk '$1 == "Wayland" && $2 == "display:" {print $3}'
}
# Wait for consecutive matching samples. Some Android activities take focus briefly.
wait_for_value() {
    local end=$((SECONDS + $1)) required=$2 expected=$3 value matches=0
    shift 3
    while (( SECONDS < end )); do
        if [[ -n ${android_pid:-} ]] && ! kill -0 "$android_pid" 2>/dev/null; then return 1; fi
        if value=$(timeout -k 1 3 "$@" 2>/dev/null) && [[ $value == "$expected" ]]; then
            matches=$((matches + 1))
            if (( matches >= required )); then return 0; fi
        else
            matches=0
        fi
        sleep 0.5
    done
    return 1
}
focus_probe=(/usr/bin/python3 "$project/reader_android.py" focus)
permission_prompt=com.android.permissioncontroller
open_window() {
    local previous current end
    if [[ $1 == recover && ${android_action[0]} == app ]]; then
        previous=$(timeout -k 1 3 "${focus_probe[@]}" 2>/dev/null) || previous=
        if [[ $previous == "$permission_prompt" ]]; then
            # Waydroid draws nothing for an app task that holds only a
            # permission prompt. Show it in the full UI until it is answered.
            timeout -k 1 5 waydroid show-full-ui || true
            end=$((SECONDS + 180))
            while previous=$(timeout -k 1 3 "${focus_probe[@]}" 2>/dev/null) &&
                  [[ $previous == "$permission_prompt" ]]; do
                (( SECONDS < end )) || return 0
                sleep 0.5
            done
        fi
        if [[ $previous != com.amazon.kindle ]]; then
            # Replace the inactive app surface so it will accept future resizes.
            timeout -k 1 5 waydroid show-full-ui || true
            timeout -k 1 15 waydroid "${android_action[@]}" || return 1
            if wait_for_value 5 4 com.amazon.kindle "${focus_probe[@]}"; then return 0; fi
            current=$(timeout -k 1 3 "${focus_probe[@]}" 2>/dev/null) || current=
            # If the old task took focus back, bring Kindle forward once more.
            # Leave a new permission or sign-in activity available for input.
            if [[ $current == "$previous" || $current == com.android.launcher3 ]]; then
                timeout -k 1 15 waydroid "${android_action[@]}" || return 1
                wait_for_value 6 4 com.amazon.kindle "${focus_probe[@]}"
                return $?
            fi
            return 0
        fi
    fi
    timeout -k 1 15 waydroid "${android_action[@]}"
}
if ! flock -n 9; then
    xdotool search --name '^Kindle for Android$' windowactivate 2>/dev/null || true
    if [[ ${1:-} != --setup ]]; then
        socket_name=$(active_display)
        if [[ $socket_name =~ ^kindle-session\.[[:alnum:]]+$ &&
              -S "$runtime/${socket_name#kindle-}/vnc.sock" && -S "$XDG_RUNTIME_DIR/$socket_name" ]]; then
            work="$runtime/${socket_name#kindle-}"
            if [[ ! -e "$work/starting" ]]; then
                export WAYLAND_DISPLAY="$socket_name"
                open_window recover 9>&-
            elif [[ $(<"$work/starting") == *-failed ]]; then
                touch "$work/retry"
            fi
        fi
    fi
    exit 0
fi

# Do not trust the CLI's STOPPED fallback on a D-Bus failure. A successful
# read-only query to the already-running manager must explicitly establish
# that there is no existing session.
if ! status=$(timeout -k 1 3 /usr/bin/python3 "$project/waydroid_session_status.py"); then
    echo "Could not check Waydroid status. The reader was not started." >&2
    exit 1
fi
case "$status" in
    EMPTY) ;;
    PRESENT)
        echo "Close the other Waydroid session before starting the reader." >&2
        exit 1
        ;;
    *)
        echo "Could not check Waydroid status. The reader was not started." >&2
        exit 1
        ;;
esac

viewer="$project/kindle-android-viewer.py"
# Start both displays at the saved size. The viewer updates them after a resize.
geometry=$(/usr/bin/python3 "$viewer" --output-geometry)
[[ $geometry =~ ^([0-9]+)x([0-9]+)$ ]]
width=${BASH_REMATCH[1]}
height=${BASH_REMATCH[2]}
work=$(mktemp -d "$runtime/session.XXXXXX")
background_prop=persist.waydroid.no_background_subsurface
restart_session=75
pids=()
stop_android() {
    if [[ $(active_display) == "$socket_name" ]]; then
        if [[ -f "$work/background-prop" ]]; then
            timeout -k 1 3 waydroid prop set "$background_prop" "$(<"$work/background-prop")" || true
        fi
        timeout -k 1 6 waydroid session stop >/dev/null 2>&1 || true
    fi
    if kill "$android_pid" 2>/dev/null; then
        timeout 4 tail --pid="$android_pid" -s 0.1 -f /dev/null || kill -KILL "$android_pid" 2>/dev/null || true
    fi
    wait "$android_pid" 2>/dev/null || true
    unset android_pid
}
cleanup() {
    trap - EXIT INT TERM HUP
    if [[ -n ${startup_pid:-} ]]; then
        kill "$startup_pid" 2>/dev/null || true
        wait "$startup_pid" 2>/dev/null || true
    fi
    # Stop Android before disconnecting its display. Keep the user's app data.
    if [[ -n ${android_pid:-} ]]; then
        stop_android
    fi
    for pid in "${pids[@]}"; do kill "$pid" 2>/dev/null || true; done
    wait || true
    rm -f -- "$work/Xauthority" "$work/vnc.sock" "$work/display" "$work/starting"{,.tmp} "$work/background-prop" "$work/retry"
    rmdir -- "$work" 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 0' INT TERM HUP

# X reads the cookie at startup. Add its allocated display number for X clients.
cookie=$(mcookie)
touch "$work/Xauthority"
xauth -q -f "$work/Xauthority" source - <<< "add :0 . $cookie"
Xtigervnc -displayfd 3 -auth "$work/Xauthority" -nolisten tcp -s 0 -geometry "${width}x${height}" \
    -depth 24 -SecurityTypes None -rfbport -1 -UseIPv4=0 -UseIPv6=0 \
    -rfbunixpath "$work/vnc.sock" -AcceptSetDesktopSize=1 -AlwaysShared \
    3>"$work/display" 9>&- &
x_pid=$!
pids+=("$x_pid")
for ((i=0; i<100; i++)); do
    [[ -s "$work/display" && -S "$work/vnc.sock" ]] && break
    kill -0 "$x_pid" || exit 1
    sleep 0.1
done
read -r number < "$work/display"
[[ "$number" =~ ^[0-9]+$ && -S "$work/vnc.sock" ]]
xauth -q -f "$work/Xauthority" source - <<< "add :$number . $cookie"
unset cookie

socket_name="kindle-${work##*/}"
DISPLAY=":$number" XAUTHORITY="$work/Xauthority" weston --backend=x11 --renderer=pixman \
    --shell=kiosk-shell.so --socket="$socket_name" --width="$width" --height="$height" \
    --idle-time=0 --no-config 9>&- &
weston_pid=$!
pids+=("$weston_pid")
for ((i=0; i<100; i++)); do
    [[ -S "$XDG_RUNTIME_DIR/$socket_name" ]] && break
    kill -0 "$weston_pid" || exit 1
    sleep 0.1
done
[[ -S "$XDG_RUNTIME_DIR/$socket_name" ]]

set_stage() {
    printf '%s\n' "$1" > "$work/starting.tmp"
    mv -f -- "$work/starting.tmp" "$work/starting"
}
await_retry() {
    set_stage "$1"
    until [[ -e "$work/retry" ]]; do sleep 0.25; done
    if [[ $1 == boot-failed ]]; then set_stage boot; else set_stage opening; fi
    rm -f -- "$work/retry"
}
configure_surface() {
    # Waydroid reads this property when it creates a window. A separate
    # background surface keeps its initial size when the book is resized.
    local previous
    previous=$(timeout -k 1 3 waydroid prop get "$background_prop") || return 1
    if [[ $previous != true ]]; then
        if [[ ! -f "$work/background-prop" ]]; then
            printf '%s\n' "$previous" > "$work/background-prop" || return 1
        fi
        timeout -k 1 3 waydroid prop set "$background_prop" true &&
            [[ $(timeout -k 1 3 waydroid prop get "$background_prop") == true ]]
    fi
}
open_ui() {
    local attempt=start
    export WAYLAND_DISPLAY="$socket_name"
    if ! wait_for_value 60 1 1 waydroid prop get sys.boot_completed || [[ $(active_display) != "$socket_name" ]]; then
        await_retry boot-failed
        return "$restart_session"
    fi
    while kill -0 "$android_pid" 2>/dev/null; do
        set_stage opening
        if ! configure_surface; then
            await_retry display-failed
        elif open_window "$attempt" && wait_for_value 15 "${ready_probe[@]}"; then
            rm -f -- "$work/starting"
            return 0
        else
            await_retry open-failed
            attempt=recover
        fi
    done
    return "$restart_session"
}
if [[ ${1:-} == --setup ]]; then
    ready_probe=(1 Waydroid waydroid prop get waydroid.active_apps)
else
    ready_probe=(4 com.amazon.kindle "${focus_probe[@]}")
fi
set_stage boot
/usr/bin/python3 "$viewer" "$work/vnc.sock" "${1:-}" 9>&- &
pids+=("$!")
while true; do
    WAYLAND_DISPLAY="$socket_name" waydroid session start 9>&- &
    android_pid=$!
    open_ui 9>&- &
    startup_pid=$!
    result=0
    wait -n -p finished "${pids[@]}" "$startup_pid" || result=$?
    [[ $finished == "$startup_pid" ]] || exit "$result"
    unset startup_pid
    if (( result == 0 )); then break; fi
    if (( result != restart_session )); then exit "$result"; fi
    set_stage boot
    stop_android
done
wait -n "${pids[@]}" "$android_pid"
