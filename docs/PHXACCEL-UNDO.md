# Taking PhxAccel back out

How to remove `PhxAccel.kext` when a Mac no longer starts properly with it. This prepares step D4 of the
[8700G display plan](RYZEN-8700G-DISPLAY-PLAN.md). **Do the practice run before installing `PhxAccel`.**

`tools/phxaccel-undo.sh` puts back the driver collection (AuxKC) saved before the install, then moves `PhxAccel.kext` out of
`/Library/Extensions`. It checks the backup before changing anything, deletes nothing, and can safely be run again if it is
interrupted. It does not touch OpenCore, NVRAM, Mesa, the Metal plugin or the startup job.

This is not a full backup of the Mac. Make one of those as well before D4.

## Before installing

With `PhxAccel` not installed, put the script and a backup on the rescue stick:

```sh
cp tools/phxaccel-undo.sh /Volumes/PHXRESCUE/
sh /Volumes/PHXRESCUE/phxaccel-undo.sh backup
```

It must end with `BACKUP OK`. The backup only fits the macOS build it was made on. Before a macOS update, undo first; after
it, repeat D0 and make a new backup.

## Practice run

1. Shut down, wait 30 seconds, and start from the rescue stick.
2. In the OpenCore menu press Space to show the hidden entries, then choose **Recovery**.
3. Open **Utilities > Terminal** and run:

   ```sh
   sh /Volumes/PHXRESCUE/phxaccel-undo.sh check
   ```

4. Before the install it must say `backup: good`, `writable: yes` and `NOTHING TO DO`. `check` never changes anything.
5. Type `exit`, then shut down from the Apple menu.

## If the Mac does not start after the install

1. Start from the rescue stick, which switches both parts of `PhxAccel` off. If macOS starts, run this in Terminal:

   ```sh
   sudo sh /Volumes/PHXRESCUE/phxaccel-undo.sh undo
   ```

2. If macOS does not start, open Recovery as in the practice run and use the same command without `sudo`.
3. Wait for `UNDO OK`, then shut down and start as usual.

| Message | Do this |
|---|---|
| `no macOS was found` | In Disk Utility select the volume ending in "- Data", click **Mount**, then run it again |
| `more than one macOS was found` | Add `--volume "/Volumes/<name> - Data"` with the right name |
| `the volume is read-only` | Unmount and mount it again in Disk Utility |
| `the backup is damaged`, `missing`, or from another build | Run `undo --no-backup` |

`undo --no-backup` moves the whole collection aside. The HighPoint and Apple Mobile Device kexts in it then stay unloaded
until macOS rebuilds it. That start has not been tested.

## Tested

`python3 -m unittest tests.test_phxaccel_undo` covers a damaged or missing backup, power loss, a full disk, a read-only
volume, two systems and repeated runs, on made-up volumes. macOS Recovery has no `shasum`, `cmp`, `openssl` or `python3`; to run
the tests with Recovery's own tools, attach its `BaseSystem.dmg` read-only and set `PHX_RECOVERY` to where it is mounted.
Both passed with macOS 26.6.2 (`25G83`).

It also passed as root on a disk image holding a copy of the 8700G's real driver folder and a collection linked with
`PhxAccel`. The restored collection had the original contents, owner, permissions and `restricted` flag, and the Mac's own files
did not change.

In Recovery on the 8700G, `check` run from the rescue stick found macOS at `/Volumes/MacHD` and reported a good backup, a
writable volume and nothing to do. A real `undo` has not been run in Recovery.
