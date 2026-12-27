#!/bin/sh
# SPDX-License-Identifier: MIT
#
# phxaccel-install.sh: step D4 of docs/RYZEN-8700G-DISPLAY-PLAN.md. Adds PhxAccel.kext to /Library/Extensions and to the
# driver collection (AuxKC), switched off: it does not arm phxfb-boot, claim the GPU, or touch OpenCore or NVRAM.
#
#   sh phxaccel-install.sh check   --driver <PhxAccel.kext> --sha256 <hash> --backup <dir>    changes nothing
#   sudo sh phxaccel-install.sh install (same options)
#
# --backup is the folder made by "phxaccel-undo.sh backup". The install refuses to start unless that backup fits this Mac
# as it is now, and undoes itself if a later step fails. It takes effect at the next start.
#
# Offline tests set PHX_TEST=1 and PHX_ROOT to work on copies.

set -eu
umask 022

ID=com.luuumi.PhxAccel
ROOT=
if [ "${PHX_TEST:-0}" = 1 ]; then ROOT=${PHX_ROOT:?}; fi
EXT=$ROOT/Library/Extensions
KC=$ROOT/Library/KernelCollections/AuxiliaryKernelExtensions.kc
NEW=$KC.phx-new
SYS=/System/Library/KernelCollections
UNDO=$(cd "$(dirname "$0")" && pwd)/phxaccel-undo.sh

say() { printf '%s\n' "$*"; }
die() { printf 'STOPPED: %s\n' "$*" >&2; exit 1; }
sum() { /sbin/sha256 -q "$1"; }
exists() { [ -e "$1" ] || [ -L "$1" ]; }
# "identifier version path" for every kext, codeless ones included. Fails if kmutil fails.
list() { out=$(kmutil inspect --no-header -a x86_64 -A "$1" 2>/dev/null) || return 1; printf '%s\n' "$out" | awk -F'\t' 'NF >= 3 {print $1, $2, $3}' | sort; }
undo() { PHX_VOLS=${PHX_VOLS:-$ROOT/Volumes} sh "$UNDO" "$1" --backup "$BACKUP"; }

MODE=${1:-}
case $MODE in check|install) shift ;; *) sed -n '4,13s/^# \{0,1\}//p' "$0"; exit 2 ;; esac
DRIVER= WANT= BACKUP=
while [ $# -gt 0 ]; do
    [ $# -ge 2 ] || die "$1 needs a value"
    case $1 in
        --driver) DRIVER=${2%/} ;;
        --sha256) WANT=$2 ;;
        --backup) BACKUP=${2%/} ;;
        *) die "unknown option: $1" ;;
    esac
    shift 2
done
[ -n "$DRIVER" ] && [ -n "$WANT" ] && [ -n "$BACKUP" ] || die "--driver, --sha256 and --backup are all needed"

# Everything that can be checked first.
[ -f "$UNDO" ] || die "phxaccel-undo.sh must be next to this script"
csrutil status | grep -qE 'status: disabled|Kext Signing: disabled' || die "System Integrity Protection does not allow this driver"
[ "$(plutil -extract CFBundleIdentifier raw -o - "$DRIVER/Contents/Info.plist")" = "$ID" ] || die "this is not PhxAccel.kext: $DRIVER"
[ "$(sum "$DRIVER/Contents/MacOS/PhxAccel")" = "$WANT" ] || die "the driver file is not the expected build"
codesign --verify --strict "$DRIVER" || die "the driver's signature is damaged"
if nvram phxfb-boot >/dev/null 2>&1; then die "phxfb-boot is set, so the driver would take the screen. Run: sudo nvram -d phxfb-boot"; fi
say "driver: expected build, not armed"
state=$(undo check) || die "the undo check failed"
printf '%s\n' "$state" | grep -q '^backup: good$' || die "the undo backup is not good"
printf '%s\n' "$state" | grep -q '^NOTHING TO DO' || die "this Mac no longer matches the undo backup, or PhxAccel is already installed"
before=$(list "$KC") || die "cannot read the current driver collection"
[ -n "$before" ] || die "the current driver collection is empty"
say "undo backup: good, and it matches this Mac"
say "drivers to keep:"; printf '%s\n' "$before" | sed 's/^/  /'
if [ "$MODE" = check ]; then say "CHECK OK: ready to install. Nothing was changed"; exit 0; fi

isroot=0; [ "$(id -u)" = 0 ] && isroot=1
[ "$isroot" = 1 ] || [ "${PHX_TEST:-0}" = 1 ] || die "run this with sudo"

stage=none
finish() {
    rc=$?
    trap - EXIT HUP INT TERM
    [ "$stage" != done ] || exit "$rc"
    [ "$rc" != 0 ] || rc=1
    say "The install did not finish. Taking it back out"
    if [ "$stage" = copied ]; then rm -f "$NEW"; rm -rf "$EXT/PhxAccel.kext"; fi
    if undo undo; then say "NOT INSTALLED: this Mac is as it was before"
    else say "UNDO FAILED: do not restart. Run phxaccel-undo.sh undo by hand"; fi
    exit "$rc"
}
trap finish EXIT
trap 'exit 1' HUP INT TERM

stage=copied
rm -f "$NEW"
cp -RX "$DRIVER" "$EXT/PhxAccel.kext"
if [ "$isroot" = 1 ]; then chown -R root:wheel "$EXT/PhxAccel.kext"; fi
chmod -R 755 "$EXT/PhxAccel.kext"
[ "$(sum "$EXT/PhxAccel.kext/Contents/MacOS/PhxAccel")" = "$WANT" ] || die "the installed copy does not match"

say "linking the new driver collection (up to a few minutes)"
set --
while read -r _ _ path; do set -- "$@" -p "$path"; done <<EOF
$before
EOF
kmutil create -n aux -a x86_64 --allow-missing-kdk -z -B "$SYS/BootKernelExtensions.kc" -S "$SYS/SystemKernelExtensions.kc" \
    -A "$NEW" -p "$EXT/PhxAccel.kext" "$@" || die "Apple's linker failed"
[ -s "$NEW" ] || die "Apple's linker made nothing"

# kmutil can leave a kext out and still report success: the new list must be the old one plus PhxAccel, nothing else.
after=$(list "$NEW") || die "cannot read the new driver collection"
version=$(plutil -extract CFBundleVersion raw -o - "$DRIVER/Contents/Info.plist")
expected=$(printf '%s\n%s\n' "$before" "$ID $version $EXT/PhxAccel.kext" | sort)
[ "$after" = "$expected" ] || { printf '%s\n' "$after"; die "the new driver collection does not hold the expected drivers"; }
otool -l "$NEW" | grep -q "entry_id $ID " || die "the driver's code is missing from the new collection"

[ "$isroot" = 0 ] || chown root:wheel "$NEW"
chmod 744 "$NEW"
want=$(sum "$NEW")
sync
stage=published
mv -f "$NEW" "$KC"
[ "$isroot" = 0 ] || chflags restricted "$KC" || say "NOTE: could not set the protection flag"
sync
[ "$(sum "$KC")" = "$want" ] || die "the driver collection on disk does not match"
stage=done
say "drivers now:"; printf '%s\n' "$after" | sed 's/^/  /'
say "INSTALL OK: PhxAccel is installed and switched off. It loads at the next start"
