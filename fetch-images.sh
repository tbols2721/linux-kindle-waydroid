#!/usr/bin/env bash
# Download and verify the two public Waydroid images used by the ARM64 reference.
set -euo pipefail
if [[ $# != 1 || -z $1 || -e $1 || -L $1 ]]; then
    echo 'Usage: fetch-images.sh NEW_DIRECTORY' >&2
    exit 2
fi
dest=$(realpath -m -- "$1")
stage=$(mktemp -d -- "$(dirname "$dest")/.waydroid-images.XXXXXXXX")
cleanup() {
    if [[ -d $stage ]]; then
        for file in archive.zip system.img vendor.img; do
            [[ ! -e $stage/$file ]] || rm -- "$stage/$file"
        done
        rmdir -- "$stage"
    fi
}
trap cleanup EXIT
base=https://sourceforge.net/projects/waydroid/files/images
fetch() {
    local kind=$1 path=$2 archive_sha=$3 image_sha=$4
    curl --fail --location --retry 3 --proto '=https' --proto-redir '=https' \
        "$base/$path/download" --output "$stage/archive.zip"
    (cd "$stage" && echo "$archive_sha  archive.zip" | sha256sum --check --status)
    unzip -p "$stage/archive.zip" "$kind.img" > "$stage/$kind.img"
    (cd "$stage" && echo "$image_sha  $kind.img" | sha256sum --check --status)
    rm -- "$stage/archive.zip"
}
fetch system \
    system/lineage/waydroid_arm64_only/lineage-20.0-20260927-GAPPS-waydroid_arm64_only-system.zip \
    29bf7d8b0a795f2b6972acc6bebb3607afc357b8d91a5e95310335bda87a728d \
    48af56f69d8f3f415e2278f39f6e4c3e26dde2d33902d0585f79a5872899b61d
fetch vendor \
    vendor/waydroid_arm64_only/lineage-20.0-20261022-MAINLINE-waydroid_arm64_only-vendor.zip \
    b634f6376cd20accfa835a78381e16f076057f8ca9a538a17282f25af04b44cc \
    629befa189a36fc82d35723efcc00b01e01cfee08e9f3d09872c063855863ad1
mv -nT -- "$stage" "$dest"
[[ ! -e "$stage" ]] || { echo "Destination already exists." >&2; exit 1; }
echo 'Both Waydroid images verified.'
