# Ryzen 7 8700G: taking over the display

**Status: D0 to D5 passed. `PhxAccel` runs the GPU for Metal after a manual `claim`
([results](RYZEN-8700G-METAL-PLAN.md)). It has never driven the screen here.** Each step marked **Approve** needs the owner's yes at the time.
The [firmware stage](RYZEN-8700G-FIRMWARE-PLAN.md) is done and comes first in every session that uses the GPU.

## What the code says

**Metal has to work first.** `PhxAMDFB` holds the desktop back for up to 120 seconds so that the accelerator can start
before WindowServer opens the panel. Without it the timer runs out and the startup tool's own rollback notes predict a
black panel. `phx_v2_startup.py` enforces this: `desktop: "m2"` requires `claim: true`. The project's working order is:

| Stage | Screen driven by | Accelerator |
|---|---|---|
| Before D5 | Apple's `IONDRVFramebuffer` | None |
| **M1** (now, after `claim`) | Apple's `IONDRVFramebuffer` | `NMXAccel`: Metal works in programs, the desktop is still drawn by the CPU |
| **M2** | `PhxAMDFB` | `NMXAccel`: the desktop is drawn by the GPU |

**The takeover itself is mild.** `PhxAMDFB` keeps the picture the BIOS set up: same memory, resolution and refresh rate. It
does not train the link or change the mode, so 1366x768 stays 1366x768.

**OpenCore cannot load it.** `PhxAccel.kext` holds both `PhxAMDFB` and `NMXAccel`. It links against
`IOAcceleratorFamily2`, `AppleGraphicsDeviceControl` and `IOGraphicsFamily`, which are in the System kernel collection;
OpenCore injects into the Boot collection. It must go in `/Library/Extensions` and the AuxKC **on the internal disk**, so it
is then present whichever USB stick starts the Mac. Leave the disabled copy on the test stick disabled.

**It stays off unless asked, twice:**

- `PhxAMDFB` declines unless NVRAM holds `phxfb-boot`. It deletes the variable as it starts, so one arming is one attempt
  and the next start is back on Apple's framebuffer.
- `NMXAccel` declines until `claim` runs, once per start.

## Differences from the laptop

| | Laptop | This 8700G | Consequence |
|---|---|---|---|
| Display pipe | OTG0 / HUBP0 | OTG0 / HUBP0 (D1) | None |
| Backlight | eDP PWM | None expected | None: D1 found both controllers off, so the driver does not write to them |
| Panel identity | Built-in | Reported as built-in | Cosmetic: macOS may show a brightness slider that does nothing |
| Hotplug | Not needed | Not supported | Keep the monitor connected and on |
| TMR | 64 MiB | 74 MiB | No conflict: the kext's pool and cursor are in system memory, and no constant in it falls in that range |
| macOS | 26.7.2 | 26.6.2 | `PhxAccel` uses private Apple interfaces. A mismatch can panic; D0 found none |

## Steps

| Step | What happens | Changes the Mac? | Continue only if |
|---|---|---|---|
| D0 | Build `PhxAccel` twice; check every import, and the private class layouts it overrides, against macOS 26.6.2 | No | Builds match, no import is missing, layouts agree |
| D1 | Read the display registers (below) | No, reads only | OTG0 is on, OTG1 to OTG3 are off, the scanout address is `0x8000000000` |
| D2 **Approve** | Set a harmless NVRAM variable, restart, delete it, restart | NVRAM, one test variable | It survives the first restart and is gone after the second |
| D3 **Approve** | Make a rescue USB stick: a copy of `PHXTEST` plus `-phxfboff -phxacceloff` | A third stick only | It starts macOS, with both arguments in `kern.bootargs` |
| D4 **Approve** | Back up `/Library/Extensions` and the AuxKC, then add `PhxAccel` to both. **Not armed, not claimed** | Internal disk | Two normal starts; `PhxAccel` loaded, `IONDRVFramebuffer` still drives the screen, no `NMXAccel` |
| D5 **Approve** | M1: install Mesa and the Metal plugin, start the firmware, `claim`, run small Metal tests ([plan](RYZEN-8700G-METAL-PLAN.md)) | Internal disk | Metal reports one 780M; two cold starts with no hang, reset or fault |
| D6 **Approve** | M2: install the startup job with `desktop: "m2"`, set `phxfb-boot=1`, shut down, start | NVRAM and a startup job | See below |
| D7 | Watch for 1 hour, then repeat D6 from a cold start | NVRAM again | No error, hang, reset, memory fault or WindowServer crash |

D0 and D1 can be done at any time. D2 and D3 exist to prove the way back before D4 needs it. Any `boot-args` change must also
go into the startup job's sealed `boot_args_sha256`.

### D0: result on macOS 26.6.2 (`25G83`)

`PhxAccel` was built twice from `dab4fbd` and compared with this Mac's kernel collections (`IOAcceleratorFamily2` 487.4.3).

| Check | Result |
|---|---|
| Two builds | Identical: SHA-256 `e7b5c6b8e269c6bce28c4b081a0140c9e13db1af6e3477762daef2fb311aaa51` |
| Imports | All 1,023 are exported |
| Virtual method tables | 21 classes, every slot is the expected method |
| Class sizes | All 27 private classes match, and so do the four public base classes |
| Forwarding thunks (`tahoe_fwd.h`) | All 68 point at the intended method |
| Fixed offsets into Apple's objects | Every one the driver relies on is used the same way by Apple's code. `+0x1160` in the surface class was not found; it is only printed to the log |
| Trial link with Apple's linker | Passed, together with the two HighPoint kexts already in the AuxKC. It skips kexts not owned by root |

This shows that the driver fits the interfaces, not that it runs correctly. Repeat D0 after every macOS update.

No Kernel Debug Kit is installed, so `kmutil create` needs `--allow-missing-kdk`. It also leaves out a kext it does not
accept and still reports success: always check that the finished collection contains `com.luuumi.PhxAccel`.

### D1: which pipe drives the monitor

```sh
sudo build/8700g/phxctl regs 0x5001 0x5081 0x5101 0x5181 0x4fea 0x4fef 0x3aca 0x3acb 0x3ae5 0x3ae6 0x3ac7 0x3aaa 0x63d9 0x6445
```

Result on this machine, at 1366x768:

| Registers | Meaning | Read |
|---|---|---|
| `0x5001`, `0x5081`, `0x5101`, `0x5181` | OTG0 to OTG3 control; bit 0 is on | `0x11201`, then `0x300` three times: only OTG0 is on |
| `0x4fea`, `0x4fef` | OTG0 total width and height, minus 1 | 1792x798, the standard 60 Hz timing for this mode |
| `0x3aca`/`0x3acb` | HUBP0 scanout address, low then high | `0x8000000000`, the start of VRAM |
| `0x3ae5`/`0x3ae6` | HUBP0 earliest address in use | Not read yet |
| `0x3ac7`, `0x3aaa` | HUBP0 pitch and viewport | 1408 pixels, 1366x768 |
| `0x63d9`, `0x6445` | The two backlight controllers; bit 31 is on | Both 0: off |

The first run read `0x3ae1`/`0x3ae2` (surface in use) and got 0. The driver does not use that pair. Zero-copy needs
`0x3ae5`/`0x3ae6` to equal the scanout address, so read those before testing zero-copy. The takeover does not depend on
them. Repeat D1 if the monitor, its port or the resolution changes.

### D2: result

A test variable survived a full shutdown and start, and stayed deleted after another. Each change was written out with
`IONVRAM-FORCESYNCNOW-PROPERTY`. This covers changes made from macOS; `PhxAMDFB` deleting `phxfb-boot` early in startup is
still unproven until D6.

### D3: result

The rescue stick is a copy of `PHXTEST` that differs only in `boot-args`; every file was read back and matched. With
`PHXTEST` unplugged it started macOS, `kern.bootargs` held both `-phxfboff` and `-phxacceloff`, `PhxBringup` build 36 loaded
and there was no panic. `PhxAccel` was not installed, so this proves the stick starts the Mac, not yet that the arguments
stop the driver.

### D4: install, switched off

`tools/phxaccel-install.sh` copies the driver to `/Library/Extensions`, links a new AuxKC next to the old one, checks that it
holds the old kexts plus `PhxAccel` and nothing else, and then swaps it in. If a step fails it takes everything back out. Do not use
`tools/phxctl/inst_accel.sh` or `inst_m2.sh` for this: they also change the EFI partition or the Metal plugin.

Before: a finished full backup, the [undo](PHXACCEL-UNDO.md) on the rescue stick, macOS still at the build D0 was run on, and no
firmware started since the last start.

```sh
sh tools/phxaccel-install.sh check --driver build/8700g/PhxAccel.kext --backup /Volumes/PHXRESCUE/backup \
  --sha256 e7b5c6b8e269c6bce28c4b081a0140c9e13db1af6e3477762daef2fb311aaa51
sudo sh tools/phxaccel-install.sh install --driver build/8700g/PhxAccel.kext --backup /Volumes/PHXRESCUE/backup \
  --sha256 e7b5c6b8e269c6bce28c4b081a0140c9e13db1af6e3477762daef2fb311aaa51
```

1. After `INSTALL OK`, shut down. Make the first start from the **rescue stick**, so both kill switches are set.
2. macOS may report a new system extension. Only the owner may allow it (System Settings, Privacy & Security); macOS may then
   rebuild the AuxKC itself, so check its contents again and restart, still from the rescue stick.
3. When that start is good, make two from `PHXTEST`.

After every start: `kmutil showloaded` lists `com.luuumi.PhxAccel`, `ioreg -rc IONDRVFramebuffer` still shows the screen, `ioreg`
shows no `PhxAMDFB` or `NMXAccel`, and there is no panic. **Undo:** `phxaccel-undo.sh undo`.

**Result:** passed. Installed on macOS 26.6.2 with automatic macOS updates turned off. macOS asked the owner to approve `PhxAccel` and did not
rebuild the collection. On the first start, from the rescue stick, `PhxAccel` 0.3 loaded, logged `-phxfboff: leaving the firmware
framebuffer`, and `IONDRVFramebuffer` kept the screen, with no `NMXAccel` and no panic. This proves `-phxfboff`; `-phxacceloff`
cannot be told apart from an unclaimed GPU here. Two starts from `PHXTEST`, without the kill switches, were also clean: the driver
logged `NVRAM phxfb-boot not set: leaving the firmware framebuffer this boot`.

Do not update macOS while `PhxAccel` is installed: undo first, then repeat D0 and D4 on the new version.

### D6: what a good takeover looks like

The desktop appears within 2 minutes of the Apple logo, a little later than usual. Then all of these hold:

- `ioreg -rc IOFramebuffer` shows `PhxAMDFB`, and `nvram phxfb-boot` says it is not found.
- `phx-startup` has the claimed bit (16) and not the fault bit.
- `debug.phx_hang_kills`, `debug.phx_soft_resets` and `debug.phx_uma_vram_faults` are 0.
- `debug.phxfb_zerocopy` and `debug.phxfb_hwcursor` are 0.

Do not install `phx-m2-rearm`, which arms every following start, until D7 has passed.

## Black screen and recovery

Turn on Remote Login (System Settings, General, Sharing) before D6 and test it from another device. It is often the only
way to see why a screen is black. The owner decides this: it opens SSH on the local network. Turn it off after D7.

| What happens | Do this |
|---|---|
| Black screen for up to 2 minutes after the Apple logo | Wait: the driver may be holding for the accelerator |
| Still black after 3 minutes | If SSH works, save the logs and shut down from there. Otherwise hold the power button, then PSU off for 30 seconds |
| Next start | Should be normal by itself, because the arming was used up |
| Next start is black too | Start from the rescue stick, then `sudo nvram -d phxfb-boot` |
| Panic or restart loop after D4 | Follow [Taking PhxAccel back out](PHXACCEL-UNDO.md) |
| macOS works but the picture is wrong | Shut down; do not arm again |

The rescue stick stops both parts of `PhxAccel` from starting, but the kext is still linked at startup. That is why D4 also
needs a tested way to restore the AuxKC from Recovery: [Taking PhxAccel back out](PHXACCEL-UNDO.md). Its practice run in
Recovery passed. A full backup of the Mac is still needed before D4.

## Open risks

- `NMXAccel` subclasses undocumented Apple classes. D0 found no mismatch, but a panic is still possible.
- The GPU never goes idle after `boot` (see the firmware plan). The effect on a GPU-drawn desktop is unknown.
- Sleep is untested. Keep the Mac awake in every step after `boot`.
- Apple's HighPoint and AppleMobileDevice kexts are already in the AuxKC. Rebuilding it must keep them. Check with
  `kmutil inspect -A`: `AppleMobileDevice` has no executable, so `otool` never lists it.

## Done when

D7 passes on two cold starts. Then test zero-copy, the hardware cursor and VCN, one at a time.
