# Ryzen 7 8700G: Metal in programs

**Status: done on one 8700G (2026-12-27). E1 to E9 passed: a small test program calculates and draws
correctly through Metal on two cold starts, and the desktop ran for 30 minutes with the GPU claimed.** This is step D5 of the
[display plan](RYZEN-8700G-DISPLAY-PLAN.md). Each step marked **Approve** needs the owner's yes at the time.

Goal: a small test program draws and computes on the 780M through Metal. Apple's `IONDRVFramebuffer` keeps driving the
screen and the CPU keeps drawing the desktop. Everyday apps do not use the GPU in this stage.

## What the code says

**Vulkan can be tested before anything is installed.** The Vulkan driver (Mesa RADV) opens `PhxBringup` directly, so it needs
the firmware running but neither `claim` nor files outside the project folder. It is the smallest first GPU job.

**`claim` lasts until shutdown.** It marks the GPU as ready and `NMXAccel` starts. There is no unclaim. After a shutdown
`NMXAccel` stays off again, and without it nothing loads the Metal plugin, so the installed files do nothing.

**Metal appears about 60 seconds after `claim`.** `NMXAccel` first hides the plugin's name. If no `PhxAMDFB` screen shows up
within 60 seconds, it restores the name for programs only. Do not write `debug.nvaccelfb`: that arms the display.

**With no allow-list, only the test tools get the GPU.** The plugin refuses every program unless
`/Library/GPUBundles/nvmtl-allow.txt` names it, except three built-in names: `mtlprobe`, `nvmtltest` and `nvmtlrender`.
D5 does not create that file. (`NVMTL_ENABLE` in a program's environment also lets it in; do not set it.)
Other programs that ask for Metal may still load the plugin, get no device and carry on.

**Claim at the login window, not on a logged-in desktop.** The project's startup tool refuses to claim after login
(`claim-window-missed`). The code does not say what would go wrong, and nobody has recorded trying it, so D5 follows
the tested order. That means giving the command from another device over SSH.

**Mesa should not need rebuilding.** It takes the device ID, revision and compute units from the kernel, and this branch's
`PhxBringup` reports `1002:15bf` with 12 units. Its name reads `AMD Phoenix captured profile`. E2 confirmed this offline.

## The parts

Building everything here would need about ten downloads (Mesa, its Darwin patches, meson, ninja, glslang, Rust and more). The
upstream release already contains the parts this port does not change, and the hashes of the release files are published.

| Part | From | Why |
|---|---|---|
| `libvulkan_radeon.dylib` (Mesa) | Release `v0.12.0` | Not changed by this port. SHA-256 must be `4725e09eb36657ac9494e4d51f33993ca3ebb94c454b5cfa22fa6f7328f2b7ef` |
| `libnvmtl_translate.dylib` (shader translator) | Release `v0.12.0` | Not changed by this port. SHA-256 must be `620d20749a296be50e2481cc10e62b24197798ed9c6d1a5cfcc6d8e5f6803181` |
| `air-runtime/libLLVM.dylib`, `libzstd.1.dylib`, `libvulkan.1.4.362.dylib` | Release `v0.12.0` | Third-party libraries. SHA-256 must match section 5.1 of [RELEASE-v0.12.0.md](RELEASE-v0.12.0.md) |
| `NVMTLDriver` (the Metal plugin) | **Built here** from this branch | It must match the kernel drivers, which were built from this branch |
| `mtlprobe`, `vkprobe` | Built here | Test tools. `mtlprobe` already compiles |

Two downloads, both done:

| File | Source | Size | Check |
|---|---|---|---|
| `nullarc-v0.12.0-macos26-x86_64.tar.gz` | `github.com/AgnoyZ/nullarc` releases | 60 MB | SHA-256 `b1ff174598b83e500f4ecd34d24d0d44a74a7b889e0d091b9a6c9c71419c92e1` |
| `Vulkan-Headers` tag `v1.4.362` | `github.com/KhronosGroup/Vulkan-Headers` | 3.4 MB | Commit `ee2ec5fd83dafce291024683b50dc89219333076` |

`v0.12.0` is the newest release whose source is in this branch's history. Newer releases (`v0.14.0`) hold the same Mesa and
translator. From the archive, use only the files above: **not** its kexts, `NMTrustList`, installer or startup jobs.

These are prebuilt programs made by someone else. The hashes prove that the files are the published ones, not that they are
harmless. If that is not acceptable, build Mesa and the translator from source instead; only E1 changes.

`vkprobe` needs a compiled shader that is not in the repository, and `glslangValidator` is not on this Mac, so E1 wrote that
small shader out by hand.

## Where the files go

Only new files, in one folder that is empty today:

```
/Library/GPUBundles/NVMTLDriver.bundle/Contents/{Info.plist, MacOS/NVMTLDriver, MacOS/libnvmtl_translate.dylib, MacOS/air-runtime/}
/Library/GPUBundles/nvmtl/{libvulkan_radeon.dylib, libvulkan*.dylib, radeon_icd.json, nvrm610.conf}
```

- `nvrm610.conf` holds `NVMTL_COMPUTE_WAVE_SIZE=32` and `NVMTL_AIR_COMPILER_TEX=0`. The plugin then adds `cswave32` itself.
  `NVMTL_ALLOW_NN` stays unset, so neural-network kernels, which can hang this GPU, are refused.
- Upstream moves these files into `CoreTypes.bundle` so that sandboxed apps can use them. D5 leaves that out.
- The video libraries, the allow-list, `NMTrust` and every startup job are left out too.
- The AuxKC, EFI, NVRAM and `boot-args` do not change.

Do not use `install/install.sh`, `inst_plugin.sh`, `plugdeploy.sh`, `inst_m2.sh`, `full.sh` or `phxboot.sh`: they rebuild the
AuxKC, sign the live plugin in place, open Metal to every app or arm the display.

## Steps

| Step | What happens | Changes the Mac? | Continue only if |
|---|---|---|---|
| E1 | Get the two downloads, build the plugin twice and the test tools, assemble the bundle in `build/8700g` and sign it there | Project folder only | Hashes match, builds match, no library is missing |
| E2 | Run `vkprobe` against a stand-in for `PhxBringup`, in a sandbox that blocks real drivers | No | It reports `1002:15bf` and compiles the shader |
| E3 | Write and test a script with `check`, `install` and `remove` for `/Library/GPUBundles`; copy it to the rescue stick | Rescue stick | `remove` works on a test folder with macOS's and Recovery's own tools, and refuses files it did not install |
| E4 **Approve** | Turn on Remote Login and test it from another device | A sharing setting | The other device can log in |
| E5 **Approve** | Firmware (B1 to B5), `boot`, then `vkprobe` once. **No `claim`, nothing installed** | No; the GPU runs its first job | See below |
| E6 **Approve** | Install the files, shut down, start normally. **No firmware, no `claim`** | `/Library/GPUBundles` | A normal desktop, no `NMXAccel`, no panic |
| E7 **Approve** | At the login window: firmware, `boot`, `claim`, wait 90 seconds. No Metal test | No; lasts until shutdown | `phx-startup` is `0x1f`, `NMXAccel` is present, the login window still works |
| E8 **Approve** | A new start, E7 again, then the Metal tests one at a time | No | Every test passes |
| E9 **Approve** | Another cold start, E7 and E8 again, then log in and use the desktop for 30 minutes | No | Same results, desktop normal |

E1 to E3 never touch the GPU. One start of the machine per attempt, and a full shutdown with a 30 second wait in between.

### E1 and E2: result

Everything is in the ignored folder `build/8700g/metal`; the bundle to install is in `stage`.

| Check | Result |
|---|---|
| Release archive and the five libraries used from it | All SHA-256 values match |
| Plugin built twice from this branch | Identical: SHA-256 `6e6a82145707f6d7d4344a315cb0283a35043caca07bcb36b2f43b89a686bebd` before signing |
| Loading the plugin, translator and LLVM | All load; nothing is missing |
| `vkprobe` | One GPU, `1002:15bf`; device created, shader compiled, one job sent and accepted |
| Compiled shader | Multiplies by `0x9e3779b1` and stores the result, as `fill.comp` asks |

The release's Mesa refuses its own fake-GPU mode (`mock and host-only backends are disabled`). E2 therefore used a small
stand-in that answers Mesa's calls inside the test program, with this branch's own table for the 8700G. It completes jobs
without running them, so `vkprobe` reported `0/256 correct`, as expected. This shows that the parts fit, not that the GPU works.
The plugin and translator were only loaded: Metal itself is first tested in E8.

### E3: the install and remove script

`tools/phxmetal-files.sh` has `check`, `install` and `remove`. `install` accepts only the exact prepared folder, named by its ID,
checks the copy, and puts the plugin in place last. It stops if files or an allow-list are already there, or if the GPU is
claimed. `remove` deletes nothing: it moves the files to `/Library/PhxMetal-set-aside-N`. It leaves alone anything it did not install.

ID of the folder made in E1: `1e24655b28a8e737c8d38c606604a7eaf0e6e81dec93461f5be62dba43585ddd`

`python3 -m unittest tests.test_phxmetal_files` (25 tests) passes with macOS's tools and with Recovery's own (`25G83`). They cover
power loss, failed and bad copies, changed files, a read-only volume and two systems. The real files were also installed,
checked with Recovery's tools and removed in a practice folder. As root on a disk image, install, check, remove
and a full disk also passed, with the right owner and permissions. The script is on the rescue
stick, as an identical copy. In Recovery on the 8700G, `check` run from the stick
found macOS and reported nothing installed. A real `remove` has not been run in Recovery.

### E4: result

Another device logged in over SSH twice: once with a user logged in, and once at the login window. FileVault is off, so SSH is
available before login.

### E6: installing

```sh
sudo sh tools/phxmetal-files.sh install --stage build/8700g/metal/stage \
  --id 1e24655b28a8e737c8d38c606604a7eaf0e6e81dec93461f5be62dba43585ddd
```

It must end with `INSTALL OK`. **Undo:** `phxmetal-files.sh remove`, with `sudo` in macOS and without it in Recovery.

**Result (2026-12-27): passed.** `INSTALL OK`, then a full shutdown and a normal start from `PHXTEST`. The files still matched, no
program had loaded them, `NMXAccel` was absent, `IONDRVFramebuffer` kept the screen, and there was no panic.

### Before E5, E7, E8 and E9

Save everything and close other apps. Unplug external drives except the start stick. Run `caffeinate -dims`: no sleep once B3 has
run. Never `boot --sdma`. Right after `boot`, set `sudo sysctl debug.phx_pm_gfx_max=800 debug.phx_pm_mode=1` and leave it on: it
keeps the chip cool, and slower tests are fine.

### After every GPU job

```sh
sysctl debug.phx_hang_kills debug.phx_soft_resets debug.phx_uma_vram_faults debug.phx_hang_last_reason
```

All must stay at their value from just after `boot`, with the fault bit of `phx-startup` clear. `debug.phx_wait_timeouts` may
rise: Mesa waits in 20 ms slices ([KNOWN_ISSUES.md](../KNOWN_ISSUES.md)). Save the kernel log each time.

### E5: first Vulkan job

`vkprobe` must report `1002:15bf`, compile, and print `256/256 correct`. Read that line: the program exits with 0 even when the
numbers are wrong.

**Result (2026-12-27, one start from `PHXTEST`): passed.** `vkprobe` found one GPU, `1002:15bf`, and printed `256/256 correct`.
`phx-startup` stayed at `0xf`, all four fault counters stayed 0, and the kernel log shows no GPU error. This was one small job, once.

### E7: claiming

SSH logins cannot read the Documents folder, so run the tools from a copy elsewhere in the home folder.

1. Start the Mac and stay at the login window. From the other device, log in with SSH.
2. `stat -f %Su /dev/console` must say `root`. If it names a user, someone is logged in: shut down and start over.
3. Run the firmware steps and `boot`, then check the counters.
4. `sudo build/8700g/phx_boot_bringup claim`. Do not retry it in the same start.
5. Wait 90 seconds. The kernel log should say that `MetalPluginName` was restored without arming.

Shut down from SSH afterwards.

**Result (2026-12-27): passed.** `phx-startup` was `0x1f` for the whole 90 seconds, `NMXAccel` started, all four fault counters
stayed 0 and there was no panic. After 60 seconds the log said that `MetalPluginName` was restored without arming, and that
WindowServer stays on `IONDRVFramebuffer`.

### E8: Metal tests, in this order

| Test | Shows |
|---|---|
| `mtlprobe list` | Exactly one 780M, class `NVMTL...` |
| `mtlprobe` | 4096 of 4096 numbers correct |
| `mtlprobe render` | A triangle drawn off screen and read back correctly |
| The last two, 20 times each | Still correct, counters unchanged |

**Result (2026-12-27, one cold start, at the login window): passed.** Metal listed one device, class `NVMTLDevice`. All 21 compute
runs gave `4096/4096 correct`, and all 21 drawings had 32640 red, 32896 blue and no other pixels. All fault counters and
`debug.phx_wait_timeouts` stayed 0, and the plugin's log shows `cswave32` and the 32-wide pin on. The clock was held at 800 MHz, so
this says nothing about speed.

Stop at the first failure. Neural networks, video, games, browsers and benchmarks are not part of D5. Do not run
`hangprobe`: it hangs the GPU on purpose.

### E9: result

**Passed (2026-12-27), from a second cold start.** All of E8 passed again with the same numbers. Then came a login and 30 minutes of
desktop use, sampled 180 times, 10 seconds apart:

| Reading | Result |
|---|---|
| `phx-startup` | `0x1f` every time |
| Fault counters and `debug.phx_wait_timeouts` | 0 every time |
| WindowServer | Never restarted; no new crash report |
| Graphics temperature | 26 to 43 °C, average 30 °C |
| Whole chip power | 1 to 60 W, average 23 W |

What this does not show: no app apart from `mtlprobe` was given Metal, the desktop was still drawn by the CPU, and the GPU itself
was idle during the 30 minutes. The clock was capped at 800 MHz. Long or heavy GPU work, neural networks, video, sleep and GPU
reset remain untested.

## The GPU that never goes idle

**Update from E5: it went idle after its first job.** The load reading was 0% a minute later, at 14 to 35 W for the whole chip.

| Register | Before the job | After it |
|---|---|---|
| `0x305d`, `0x305c` (doorbell range) | `0x450`, `0x0` | the same |
| `0x2004` (`GRBM_STATUS`) | `0xa800302c`, busy | `0x0000302c`, idle |
| `0x2002` | `0x1000800c` | `0x0000000c` |
| `0x2087` | `0x90000001` | `0x00000000` |

SDMA was halted throughout, so it does not explain the 99% reading. Something left active by `boot` until a first job is more
likely. E7 fits this: with
no job sent, the same registers stayed busy after `claim`. In E8 they went idle
again after the first jobs, and in E9 again, so it has happened on all three starts that ran one. What follows was written before E5.

After `boot` the GPU reports 99% load with nothing running. Reading the code rules out two suspects and leaves one:

| Suspect | Finding |
|---|---|
| Doorbell range too wide | The driver sets `0x0` to `0x450`, as Linux does. Not yet confirmed by reading it back |
| Oversubscription timer | Sent as 0, as in Linux |
| **SDMA engine left halted** | **Most likely.** `mesboot.c` explains that the power controller asks every engine before it slows the clocks, and a halted SDMA never answers. `BUGS.md` (B-34) lists running SDMA as part of the laptop fix |

This explains clocks that stay high; that it also explains the 99% reading is a guess. Starting SDMA is **not** part of D5: a similar
desktop chip reset three times in 45 minutes with it running. E5 only reads the registers, before and after `vkprobe`:

```sh
sudo build/8700g/phxctl regs 0x305d 0x305c 0x2004 0x2002 0x2087 0x219f 0x21a0
```

Expect `0x450` and `0x0` first. For D5 the effect is more heat and power, which the 800 MHz limit reduces. It does not block tests:
jobs are judged by their results, not by the load reading. Revisit it before D6.

## Stop and recover

| What happens | Do this |
|---|---|
| A test fails or a counter rises, macOS still works | Save the log, **shut down**, wait 30 seconds |
| A test hangs | Wait 1 minute: the driver ends a stuck job after about 3 seconds and tries to reset the GPU. Then shut down, even if it recovered |
| Screen freezes or goes black | If SSH works, save the log and shut down from there. Otherwise hold the power button, then PSU off for 30 seconds |
| Next start | Should be normal by itself: firmware and `claim` are gone |
| Trouble with the files installed but no `claim` | Run `phxmetal-files.sh remove`, from macOS or from Recovery |
| Panic at startup | Start from the rescue stick (`-phxacceloff` blocks `NMXAccel`); if needed, [take PhxAccel back out](PHXACCEL-UNDO.md) |

To undo D5 completely: `remove`, shut down, and turn Remote Login off if it is not needed for D6. A macOS update may also break the
private interfaces the plugin uses, so the rule stays: undo before updating.

## Open risks

- `NMXAccel` has never started here. It builds on undocumented Apple classes; D0 found no mismatch, but a panic is possible.
- macOS notices a new GPU when `claim` runs. The login window may flicker, restart or go black. Upstream claims under Apple's
  framebuffer on laptops; an 8700G with an external monitor is untested.
- The plugin built here pairs with prebuilt libraries. This exact combination has not run anywhere.
- GPU reset is unproven on this chip. A hang may mean switching the Mac off.
- This Mac has macOS's code-signing checks turned off (`amfi=0x80` and others), which is why the unsigned plugin can load without
  `NMTrust`. That was so before this work, and D5 does not change it.

## Done when

E9 passes: Metal reports one 780M, and two cold starts show no hang, reset or fault. It has. Next is D6, the
[display takeover](RYZEN-8700G-DISPLAY-PLAN.md).
