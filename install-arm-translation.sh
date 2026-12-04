#!/usr/bin/env bash
# Add Google's libndk ARM translation to Waydroid on an x86-64 host.
#
# Kindle ships only ARM builds. On an ARM64 host they run natively; on x86-64,
# Waydroid's x86_64 Android image needs libndk to run them. This uses
# casualsnek/waydroid_script at a pinned commit. It downloads libndk from a
# pinned upstream archive, checks its MD5, copies it into Waydroid's overlay
# directory and sets the native-bridge properties in waydroid.cfg.
set -euo pipefail

repo=https://github.com/casualsnek/waydroid_script.git
commit=4a50dabd97fcb632a608b1421105258862a5b994

case ${1:-} in
    "") action=install ;;
    --remove) action=remove ;;
    *) echo "Usage: $0 [--remove]" >&2; exit 2 ;;
esac
[[ $EUID == 0 ]] || { echo "Run with sudo." >&2; exit 1; }
user=${SUDO_USER:?Run with sudo from your own account.}
[[ $(uname -m) == x86_64 ]] || { echo "ARM translation is only needed on x86-64 hosts." >&2; exit 1; }
grep -q '^arch = x86_64$' /var/lib/waydroid/waydroid.cfg ||
    { echo "Initialize Waydroid with its x86_64 images first." >&2; exit 1; }

home=$(getent passwd "$user" | cut -d: -f6)
checkout="$home/.local/src/waydroid_script"
as_user() { runuser -u "$user" -- "$@"; }

apt-get install -y git python3-inquirerpy python3-tqdm python3-requests
if [[ ! -d $checkout/.git ]]; then
    as_user mkdir -p "$checkout"
    as_user git -C "$checkout" init -q
    as_user git -C "$checkout" remote add origin "$repo"
fi
as_user git -C "$checkout" fetch -q --depth 1 origin "$commit"
as_user git -C "$checkout" checkout -q --detach "$commit"
[[ $(as_user git -C "$checkout" rev-parse HEAD) == "$commit" ]]

cd "$checkout"
python3 main.py -a 13 "$action" libndk
grep -E '^ro\.(dalvik\.vm\.native\.bridge|product\.cpu\.abilist) =' /var/lib/waydroid/waydroid.cfg || true
echo "Done. Waydroid restarted its container; reopen any Android window."
