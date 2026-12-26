#!/bin/sh
# SPDX-License-Identifier: MIT
#
# phxaccel-undo.sh: take PhxAccel.kext back out of a Mac, from macOS Recovery or from macOS.
#
#   sh phxaccel-undo.sh backup              save the driver collection BEFORE PhxAccel is installed
#   sh phxaccel-undo.sh check               show what "undo" would do; changes nothing
#   sh phxaccel-undo.sh undo                restore the saved collection and move PhxAccel.kext aside
#   sh phxaccel-undo.sh undo --no-backup    last resort: move PhxAccel.kext and the collection aside
#
# Options: --volume <path>   the macOS Data volume, if more than one is found
#          --backup <dir>    where the backup is (default: "backup" next to this script)
#
# macOS needs sudo for "undo". Nothing is deleted: what is taken out goes to /Library/PhxAccel-set-aside-N
# on the same volume. Uses only tools that exist in macOS 26 Recovery: no shasum, cmp, openssl or python3.
#
# Offline tests set PHX_TEST=1, PHX_ROOT and PHX_VOLS to work on copies.

set -eu
umask 022

ID=com.luuumi.PhxAccel
KC=Library/KernelCollections/AuxiliaryKernelExtensions.kc
KEXT=Library/Extensions/PhxAccel.kext
STAGED=Library/StagedExtensions/Library/Extensions/PhxAccel.kext
ROOT=
VOLS=/Volumes
if [ "${PHX_TEST:-0}" = 1 ]; then ROOT=${PHX_ROOT:?}; VOLS=${PHX_VOLS:?}; fi

say() { printf '%s\n' "$*"; }
die() { printf 'STOPPED: %s\n' "$*" >&2; exit 1; }
sum() { /sbin/sha256 -q "$1"; }
exists() { [ -e "$1" ] || [ -L "$1" ]; }
has_phxaccel() { LC_ALL=C grep -a -q -F "$ID" "$1"; }

HERE=$(cd "$(dirname "$0")" && pwd)
BACKUP=$HERE/backup
VOLUME=
NOBACKUP=0
[ $# -ge 1 ] || { sed -n '4,17s/^# \{0,1\}//p' "$0"; exit 2; }
MODE=$1; shift
while [ $# -gt 0 ]; do
    case $1 in
        --volume) [ $# -ge 2 ] || die "--volume needs a path"; VOLUME=${2%/}; [ -n "$VOLUME" ] || VOLUME=/; shift 2 ;;
        --backup) [ $# -ge 2 ] || die "--backup needs a folder"; BACKUP=${2%/}; shift 2 ;;
        --no-backup) NOBACKUP=1; shift ;;
        *) die "unknown option: $1" ;;
    esac
done
case $MODE in backup|check|undo) ;; *) die "unknown command: $MODE (use backup, check or undo)" ;; esac

# Find the one macOS Data volume. Running macOS: "/". Recovery: something like "/Volumes/MacHD - Data".
is_data() { [ -d "$1/Library/Extensions" ] && [ -d "$1/Library/KernelCollections" ]; }
if [ -n "$VOLUME" ]; then
    [ "$VOLUME" = / ] && VOLUME=
    is_data "$VOLUME" || die "no macOS driver folders on ${VOLUME:-/}"
elif is_data "$ROOT"; then
    VOLUME=$ROOT
else
    seen=
    for v in "$VOLS"/*; do
        is_data "$v" || continue
        node=$(stat -f %d:%i "$v/Library/Extensions")
        if [ -z "$seen" ]; then
            seen=$node; VOLUME=$v
        elif [ "$seen" != "$node" ]; then
            die "more than one macOS was found: \"$VOLUME\" and \"$v\". Choose one with --volume"
        fi
    done
    [ -n "$seen" ] || die "no macOS was found. In Disk Utility select the volume ending in \"- Data\", click Mount, then try again"
fi

# macOS build of that volume, if it can be told.
BUILD=
for p in "$VOLUME" "${VOLUME% - Data}"; do
    f=$p/System/Library/CoreServices/SystemVersion.plist
    if [ -z "$BUILD" ] && [ -f "$f" ]; then BUILD=$(plutil -extract ProductBuildVersion raw -o - "$f"); fi
done
say "macOS volume: ${VOLUME:-/} (build ${BUILD:-unknown})"

if [ "$MODE" = backup ]; then
    exists "$VOLUME/$KEXT" && die "PhxAccel.kext is already installed, so this would not be a clean backup"
    [ -s "$VOLUME/$KC" ] || die "there is no driver collection to save"
    has_phxaccel "$VOLUME/$KC" && die "the driver collection already contains PhxAccel"
    [ -n "$BUILD" ] || die "the macOS build is unknown"
    exists "$BACKUP" && die "$BACKUP already exists. Rename it first"
    mkdir "$BACKUP.partial" || die "cannot create $BACKUP.partial"
    want=$(sum "$VOLUME/$KC")
    cp "$VOLUME/$KC" "$BACKUP.partial/collection.kc"
    COPYFILE_DISABLE=1 tar -cf "$BACKUP.partial/extensions.tar" -C "$VOLUME/Library" Extensions
    tar -tf "$BACKUP.partial/extensions.tar" >/dev/null
    printf '%s\n' "$want" > "$BACKUP.partial/collection.sha256"
    printf '%s\n' "$BUILD" > "$BACKUP.partial/build.txt"
    sync
    [ "$(sum "$BACKUP.partial/collection.kc")" = "$want" ] || die "the copy does not match the original"
    mv "$BACKUP.partial" "$BACKUP"
    sync
    say "BACKUP OK: $BACKUP"
    exit 0
fi

# Look at everything before changing anything.
[ ! -L "$VOLUME/$KC" ] || die "the driver collection is a link, which is not expected"
want=
if [ "$NOBACKUP" = 0 ]; then
    for f in collection.kc collection.sha256 build.txt; do [ -s "$BACKUP/$f" ] || die "the backup is missing $f in $BACKUP"; done
    want=$(cat "$BACKUP/collection.sha256")
    [ "$(sum "$BACKUP/collection.kc")" = "$want" ] || die "the backup is damaged: its checksum does not match"
    has_phxaccel "$BACKUP/collection.kc" && die "the backup itself contains PhxAccel"
    saved=$(cat "$BACKUP/build.txt")
    if [ -z "$BUILD" ]; then
        say "NOTE: the backup is from macOS build $saved; the installed build could not be read"
    elif [ "$BUILD" != "$saved" ]; then
        die "the backup is from macOS build $saved but $BUILD is installed. Use: undo --no-backup"
    fi
    say "backup: good"
fi

do_kc=0
if [ -f "$VOLUME/$KC" ]; then
    now=$(sum "$VOLUME/$KC")
    if [ "$NOBACKUP" = 1 ]; then do_kc=1; elif [ "$now" != "$want" ]; then do_kc=1; fi
    if has_phxaccel "$VOLUME/$KC"; then say "driver collection: contains PhxAccel"; else say "driver collection: does not contain PhxAccel"; fi
else
    now=
    say "driver collection: missing"
    [ "$NOBACKUP" = 1 ] || do_kc=1
fi
do_kext=0; exists "$VOLUME/$KEXT" && do_kext=1
do_staged=0; exists "$VOLUME/$STAGED" && do_staged=1

if [ "$MODE" = check ]; then
    w=yes
    for d in Library Library/Extensions Library/KernelCollections; do [ -w "$VOLUME/$d" ] || w="no (normal in macOS without sudo; a problem in Recovery)"; done
    say "writable: $w"
fi
if [ "$do_kc$do_kext$do_staged" = 000 ]; then
    say "NOTHING TO DO: PhxAccel is not installed and the driver collection is already right"
    exit 0
fi
if [ "$do_kc" = 1 ]; then
    if [ "$NOBACKUP" = 1 ]; then say "to do: move the driver collection aside"; else say "to do: restore the saved driver collection"; fi
fi
[ "$do_kext" = 0 ] || say "to do: move /$KEXT aside"
[ "$do_staged" = 0 ] || say "to do: move /$STAGED aside"
if [ "$MODE" = check ]; then
    say "CHECK ONLY: nothing was changed"
    exit 0
fi

isroot=0; [ "$(id -u)" = 0 ] && isroot=1
[ "$isroot" = 1 ] || [ "${PHX_TEST:-0}" = 1 ] || die "run this with sudo"
[ -w "$VOLUME/Library/KernelCollections" ] || die "the volume is read-only. Mount it with Disk Utility, then try again"

n=1
while exists "$VOLUME/Library/PhxAccel-set-aside-$n"; do n=$((n + 1)); done
ASIDE=$VOLUME/Library/PhxAccel-set-aside-$n
mkdir "$ASIDE"

# The collection goes first: once it is right, the driver no longer loads, even if power is lost before the rest.
if [ "$do_kc" = 1 ] && [ "$NOBACKUP" = 0 ]; then
    new=$VOLUME/$KC.phx-new
    rm -f "$new"
    trap 'rm -f "$new"' EXIT
    if [ -n "$now" ]; then
        cp "$VOLUME/$KC" "$ASIDE/AuxiliaryKernelExtensions.kc"
        [ "$(sum "$ASIDE/AuxiliaryKernelExtensions.kc")" = "$now" ] || die "could not keep a copy of the current collection. Nothing was changed"
    fi
    cp "$BACKUP/collection.kc" "$new"
    chmod 744 "$new"
    [ "$isroot" = 0 ] || chown root:wheel "$new"
    sync
    [ "$(sum "$new")" = "$want" ] || die "the restored copy does not match. Nothing was changed"
    mv -f "$new" "$VOLUME/$KC"
    trap - EXIT
    # Apple's protection flag; the collection works without it.
    [ "$isroot" = 0 ] || chflags restricted "$VOLUME/$KC" || say "NOTE: could not set the protection flag"
    sync
elif [ "$do_kc" = 1 ]; then
    mv "$VOLUME/$KC" "$ASIDE/AuxiliaryKernelExtensions.kc"
    sync
fi
[ "$do_kext" = 0 ] || mv "$VOLUME/$KEXT" "$ASIDE/PhxAccel.kext"
[ "$do_staged" = 0 ] || mv "$VOLUME/$STAGED" "$ASIDE/PhxAccel-staged.kext"
sync

# Prove the result from what is on the disk now.
exists "$VOLUME/$KEXT" && die "PhxAccel.kext is still there"
exists "$VOLUME/$STAGED" && die "the staged PhxAccel.kext is still there"
if [ "$NOBACKUP" = 1 ]; then
    exists "$VOLUME/$KC" && die "the driver collection is still there"
else
    [ "$(sum "$VOLUME/$KC")" = "$want" ] || die "the driver collection does not match the backup"
fi
say "UNDO OK: PhxAccel is out. Moved aside to $ASIDE"
say "Shut down, then start as usual."
