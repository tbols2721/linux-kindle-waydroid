#!/usr/bin/env bash
set -euo pipefail
umask 077

case ${1:-} in
    ""|--reopen) android_action=(app launch com.amazon.kindle) ;;
    --setup) android_action=(show-full-ui) ;;
    *) echo "Usage: $0 [--setup|--reopen]" >&2; exit 2 ;;
esac

runtime="${XDG_RUNTIME_DIR:?}/kindle-reader"
install -d -m 700 "$runtime"
exec 9>"$runtime/launcher.lock"
if ! flock -n 9; then
    if [[ ${1:-} == --reopen ]]; then
        # Target the running reader's compositor. During startup its original
        # launcher is already responsible for starting Android.
        socket_name=$(waydroid status | awk '$1 == "Wayland" && $2 == "display:" {print $3}')
        if [[ $socket_name =~ ^kindle-session\.[[:alnum:]]+$ &&
              -S "$runtime/${socket_name#kindle-}/vnc.sock" && -S "$XDG_RUNTIME_DIR/$socket_name" ]]; then
            WAYLAND_DISPLAY="$socket_name" waydroid "${android_action[@]}" 9>&-
        fi
    fi
    xdotool search --name '^Kindle for Android$' windowactivate 2>/dev/null || true
    exit 0
fi

if waydroid status | grep -Eq '^Session:[[:space:]]+RUNNING'; then
    echo "Close the other Waydroid session before starting the reader." >&2
    exit 1
fi

viewer="$(dirname "$(realpath "$0")")/kindle-android-viewer.py"
# Match the last reading height. Keep Weston fixed while the viewer resizes.
geometry=$(/usr/bin/python3 "$viewer" --output-geometry)
[[ $geometry =~ ^([0-9]+)x([0-9]+)$ ]]
width=${BASH_REMATCH[1]}
height=${BASH_REMATCH[2]}
work=$(mktemp -d "$runtime/session.XXXXXX")
pids=()
cleanup() {
    trap - EXIT INT TERM HUP
    # Stop Android before disconnecting its display. Keep the user's app data.
    if [[ -n ${android_pid:-} ]]; then
        timeout 4 /usr/bin/python3 "$viewer" --restore-scaling 2>/dev/null || true
        waydroid session stop >/dev/null 2>&1 || true
    fi
    for pid in "${pids[@]}"; do kill "$pid" 2>/dev/null || true; done
    wait || true
    rm -f -- "$work/Xauthority" "$work/vnc.sock" "$work/display"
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
    -rfbunixpath "$work/vnc.sock" -AcceptSetDesktopSize=0 -AlwaysShared \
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

WAYLAND_DISPLAY="$socket_name" waydroid "${android_action[@]}" 9>&- &
android_pid=$!
pids+=("$android_pid")
/usr/bin/python3 "$viewer" "$work/vnc.sock" 9>&- &
pids+=("$!")
wait -n "${pids[@]}"
