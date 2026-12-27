#!/bin/sh
# SPDX-License-Identifier: MIT
#
# phxmetal-files.sh: put the Metal plugin and Vulkan driver in /Library/GPUBundles, or take them out again.
# Steps E3 and E6 of docs/RYZEN-8700G-METAL-PLAN.md.
#
#   sh phxmetal-files.sh id      --stage <dir>                 print the ID of a prepared folder
#   sh phxmetal-files.sh check                                 show what is installed; changes nothing
#   sh phxmetal-files.sh install --stage <dir> --id <hash>     macOS only, with sudo
#   sh phxmetal-files.sh remove                                macOS with sudo, or macOS Recovery
#
# Option: --volume <path>   the macOS Data volume, if more than one is found
#
# "install" refuses anything but the exact prepared folder and never replaces files. "remove" deletes nothing: it moves the
# files to /Library/PhxMetal-set-aside-N on the same volume. Neither touches drivers, NVRAM, OpenCore or the GPU, and neither
# gives any app access to Metal. "check" and "remove" use only tools that exist in macOS 26 Recovery.
#
# Offline tests set PHX_TEST=1, PHX_ROOT and PHX_VOLS to work on copies.

set -eu
umask 022
LC_ALL=C; export LC_ALL

DIR=Library/GPUBundles
ITEMS="NVMTLDriver.bundle nvmtl"
LIST=nvmtl/phx-files.txt
ROOT=
VOLS=/Volumes
if [ "${PHX_TEST:-0}" = 1 ]; then ROOT=${PHX_ROOT:?}; VOLS=${PHX_VOLS:?}; fi

say() { printf '%s\n' "$*"; }
die() { printf 'STOPPED: %s\n' "$*" >&2; exit 1; }
sum() { /sbin/sha256 -q "$1"; }
exists() { [ -e "$1" ] || [ -L "$1" ]; }
# One line for every file and link in a folder that holds both items: "hash path" or "link>target path".
describe() {
    (
        cd "$1" || exit 1
        # shellcheck disable=SC2086
        all=$(find $ITEMS ! -type d ! -path "$LIST") || exit 1
        printf '%s\n' "$all" | sort | while IFS= read -r f; do
            case $f in *[!A-Za-z0-9._/-]*|'') exit 1 ;; esac
            if [ -L "$f" ]; then t=$(stat -f %Y "$f") || exit 1; printf 'link>%s %s\n' "$t" "$f"
            elif [ -f "$f" ]; then h=$(sum "$f") || exit 1; printf '%s %s\n' "$h" "$f"
            else exit 1; fi
        done
    )
}
text_id() { printf '%s\n' "$1" | /sbin/sha256 -q; }

STAGE= WANT= VOLUME=
[ $# -ge 1 ] || { sed -n '4,17s/^# \{0,1\}//p' "$0"; exit 2; }
MODE=$1; shift
while [ $# -gt 0 ]; do
    [ $# -ge 2 ] || die "$1 needs a value"
    case $1 in
        --stage) STAGE=${2%/} ;;
        --id) WANT=$2 ;;
        --volume) VOLUME=${2%/}; [ -n "$VOLUME" ] || VOLUME=/ ;;
        *) die "unknown option: $1" ;;
    esac
    shift 2
done
case $MODE in id|check|install|remove) ;; *) die "unknown command: $MODE (use id, check, install or remove)" ;; esac

if [ "$MODE" = id ] || [ "$MODE" = install ]; then
    [ -n "$STAGE" ] || die "--stage is needed"
    for i in $ITEMS; do [ -d "$STAGE/$i" ] && [ ! -L "$STAGE/$i" ] || die "$STAGE has no $i folder"; done
    exists "$STAGE/$LIST" && die "$STAGE/$LIST must not exist beforehand"
    files=$(describe "$STAGE") || die "cannot read $STAGE, or it holds an unexpected file name"
    id=$(text_id "$files")
    if [ "$MODE" = id ]; then say "$id"; exit 0; fi
fi

# Find the one macOS Data volume. Running macOS: "/". Recovery: something like "/Volumes/MacHD - Data".
is_data() { [ -d "$1/Library/Extensions" ] && [ -d "$1/Library/KernelCollections" ]; }
if [ -n "$VOLUME" ]; then
    [ "$VOLUME" = / ] && VOLUME=
    is_data "$VOLUME" || die "no macOS folders on ${VOLUME:-/}"
elif is_data "$ROOT"; then
    VOLUME=$ROOT
else
    [ "$MODE" != install ] || die "install works only in macOS, not in Recovery"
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
HOME_DIR=$VOLUME/$DIR
say "macOS volume: ${VOLUME:-/}"
[ ! -L "$HOME_DIR" ] || die "/$DIR is a link, which is not expected"
isroot=0; [ "$(id -u)" = 0 ] && isroot=1
privileged() { [ "$isroot" = 1 ] || [ "${PHX_TEST:-0}" = 1 ] || die "run this with sudo"; }

present=
for i in $ITEMS .phx-new; do if exists "$HOME_DIR/$i"; then present="$present $i"; fi; done
allow=
for f in "$DIR/nvmtl-allow.txt" Library/Extensions/nvmtl-allow.txt; do if exists "$VOLUME/$f"; then allow="$allow /$f"; fi; done
[ -z "$allow" ] || say "NOTE: apps may get Metal through$allow, which this script did not make"

if [ "$MODE" = install ]; then
    [ -n "$WANT" ] || die "--id is needed"
    [ "$id" = "$WANT" ] || die "$STAGE is not the expected set of files (its ID is $id)"
    codesign --verify --deep --strict "$STAGE/NVMTLDriver.bundle" || die "the plugin's signature is damaged"
    [ -z "$allow" ] || die "remove that list first"
    [ -d "$HOME_DIR" ] || die "/$DIR does not exist"
    [ -z "$present" ] || die "already there:$present. Use check, then remove"
    if ioreg -rc NMXAccel -d0 | grep -q NMXAccel; then die "the GPU is claimed. Shut down, start again, then install"; fi
    privileged
    new=$HOME_DIR/.phx-new
    trap 'rc=$?; trap - EXIT HUP INT TERM; rm -rf "$new"; [ "$rc" != 0 ] || rc=1; exit "$rc"' EXIT
    trap 'exit 1' HUP INT TERM
    mkdir "$new"
    for i in $ITEMS; do cp -RX "$STAGE/$i" "$new/$i"; done
    printf '%s\n' "$files" > "$new/$LIST"
    if [ "$isroot" = 1 ]; then chown -hR root:wheel "$new"; fi
    chmod -R u+rwX,go+rX,go-w "$new"
    sync
    got=$(describe "$new") || die "cannot read the copy"
    [ "$got" = "$files" ] || die "the copy does not match"
    codesign --verify --deep --strict "$new/NVMTLDriver.bundle" || die "the copy's signature is damaged"
    # The plugin goes last: Metal can only find it once everything it needs is in place.
    mv "$new/nvmtl" "$HOME_DIR/nvmtl"
    if ! mv "$new/NVMTLDriver.bundle" "$HOME_DIR/NVMTLDriver.bundle"; then
        mv "$HOME_DIR/nvmtl" "$new/nvmtl"
        die "could not put the plugin in place"
    fi
    trap - EXIT HUP INT TERM
    rmdir "$new"
    sync
    got=$(describe "$HOME_DIR") || die "cannot read the installed files. Use remove"
    [ "$got" = "$files" ] || die "the installed files do not match. Use remove"
    say "INSTALL OK: the Metal files are in place. They do nothing until the GPU is claimed"
    exit 0
fi

if [ -z "$present" ]; then
    say "NOTHING INSTALLED: there are no Metal files in /$DIR"
    if [ "$MODE" = remove ]; then say "NOTHING TO DO"; else say "CHECK ONLY: nothing was changed"; fi
    exit 0
fi
say "found in /$DIR:$present"
ours=yes
if exists "$HOME_DIR/nvmtl" || exists "$HOME_DIR/NVMTLDriver.bundle"; then
    { [ -f "$HOME_DIR/$LIST" ] && [ ! -L "$HOME_DIR/$LIST" ] && [ ! -L "$HOME_DIR/nvmtl" ]; } || ours=no
fi
say "installed by this script: $ours"

if [ "$MODE" = check ]; then
    if [ "$ours" = yes ] && [ "$present" = " NVMTLDriver.bundle nvmtl" ]; then
        got=$(describe "$HOME_DIR") || got=unreadable
        state=good
        [ "$got" = "$(cat "$HOME_DIR/$LIST")" ] || state="changed since the install"
        [ "$isroot" = 0 ] || [ -z "$(find "$HOME_DIR/nvmtl" "$HOME_DIR/NVMTLDriver.bundle" ! -user root)" ] || state="not owned by root"
        [ -z "$(find "$HOME_DIR/nvmtl" "$HOME_DIR/NVMTLDriver.bundle" ! -type l -perm +022)" ] || state="writable by others"
        say "files: $state (ID $(text_id "$(cat "$HOME_DIR/$LIST")"))"
    else
        say "files: incomplete or unknown"
    fi
    w=yes
    for d in Library "$DIR"; do [ -w "$VOLUME/$d" ] || w="no (normal in macOS without sudo; a problem in Recovery)"; done
    say "writable: $w"
    say "CHECK ONLY: nothing was changed"
    exit 0
fi

# remove
[ "$ours" = yes ] || die "these files were not put here by this script, so it leaves them alone"
privileged
{ [ -w "$VOLUME/Library" ] && [ -w "$HOME_DIR" ]; } || die "the volume is read-only. Mount it with Disk Utility, then try again"
n=1
while exists "$VOLUME/Library/PhxMetal-set-aside-$n"; do n=$((n + 1)); done
ASIDE=$VOLUME/Library/PhxMetal-set-aside-$n
mkdir "$ASIDE"
# The plugin goes first, and the folder with the file list last, so an interrupted remove can simply be run again.
for i in NVMTLDriver.bundle .phx-new nvmtl; do
    if exists "$HOME_DIR/$i"; then mv "$HOME_DIR/$i" "$ASIDE/$i"; fi
done
sync
for i in $ITEMS .phx-new; do if exists "$HOME_DIR/$i"; then die "$i is still there"; fi; done
say "REMOVE OK: the Metal files are out. Moved aside to $ASIDE"
say "Shut down, then start as usual."
