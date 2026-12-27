# Ryzen 7 8700G: starting the GPU firmware

**Status: done on one 8700G** (2026-12-25, 4 GiB UMA). B1 to B5 passed on three cold starts, B7 and B8 on two. Each step
marked **Approve** needs the owner's yes at the time.

- **B4:** the PSP accepted all 17 firmware parts from release `20261019` (`loaded_mask=0x1ffff`).
- **B5:** `phase=3(done)`; the graphics clock went from 0 to 800 MHz and the picture stayed up.
- **B6:** over 10 minutes at light use, graphics 28 to 30 °C and whole chip 10 to 47 W (average 17 W), with no upward trend
  and no errors, hangs or resets. `phx-pm-gpu-mw` reports VDDCR_VDD, which likely includes the CPU cores.
- **B7:** `state=2(succeeded)`, `phase=9`, `mes_fence=3`; both queues were adopted and `phx-startup` reached `0xf`.
- **B8:** two 30-minute watches, graphics 38 to 43 °C and whole chip 39 and 42 W on average, level throughout, with no
  errors, hangs, resets or memory faults.
- **Repeats:** a second `stage-fw` or `boot` in the same start was refused (`0xe00002c5`) and disturbed nothing.

**Open: the GPU never goes idle after B7.** The SMU reports 99% load and holds 2900 MHz, so the chip draws more than it
should (about 40 W on average, against 17 W in B6). Nothing is stuck: the graphics ring's read and write pointers match (960) and
MES answered every command. `GRBM_STATUS` is `0xa800302c`, the value `mesboot.c` records at idle on a laptop (Linux:
`0x302c`). Both causes named there, the doorbell range and the oversubscription timer, are already handled, so this one is
unknown.

Workaround until Metal needs the speed: `sudo sysctl debug.phx_pm_gfx_max=800 debug.phx_pm_mode=1` after `boot`. In a
1-minute sample it brought the chip to 28 W and the graphics to 34 °C; the load still read 99%. Set both to 0 to undo it.
A shutdown clears it.

B3 failed on its first try: the PSP accepted the TOC and answered that it needs a **74 MiB** TMR (`0x4A00000`). The driver
asked for the laptops' 64 MiB, and SETUP_TMR returned `0xffff0006` (bad parameters). It now asks for the size
the PSP reports. 64 MiB stays at `0x8000000`; 74 MiB goes to `0x7A00000`, so it ends where the VCN windows start.
`bringup5.sh` still asks for 64 MiB and cannot work on this chip.

This plan covers step 2 of [RYZEN-8700G.md](RYZEN-8700G.md): PSP and MES. Display takeover, Metal and video come later.

## Starting point

`PhxBringup` build 36 attaches from a test USB stick, SMU interface 8 answers, and the UMA carve-out is 4 GiB at
`0x770000000`. The working setup is on a second stick that stays untouched. `PhxAccel`, the Metal plugin and Mesa are
not installed, and stay that way for this stage.

## Route

Use `tools/phxctl/phx_boot_bringup.c`. It asks the driver to run a fixed sequence: there is no address, register or
payload to get wrong, and the driver refuses a second attempt in the same boot. Do **not** use `bringup5.sh`, `full.sh` or
`mesboot`: they do the same job through raw register writes and arm a timed reboot. The stick needs a
`PhxBringup` with the TMR fix (still build 36); OpenCore and `boot-args` do not change. Keep `phxdebug=1`.

## Firmware files

Nine files from AMD, published in linux-firmware (`gitlab.com/kernel-firmware/linux-firmware`, `amdgpu/`), 1.6 MB in all,
under `LICENSES/LICENSE.amdgpu.txt`. Use tag **`20261019`** (commit `a2dcb924f089`). The `20260916` release named in `environment.md` does **not**
fit: its `gc_11_0_1_mes_2.bin` is 263696 bytes and the driver needs 266976.

| File | Bytes | SHA-256 at `20261019` |
|---|---:|---|
| `psp_13_0_4_toc.bin` | 2560 | `11e3529d748e2b6b204681183360a6ead80665b8deda996dfcf35973f789fc3d` |
| `gc_11_0_1_pfp.bin` | 263424 | `449c72cae1c57838185197ad4003aeee7ccbdba892a28bb2624d9e85f57a2df1` |
| `gc_11_0_1_me.bin` | 263424 | `62c5e749ad848941e5d8b85f66eeb2b969ee82919724dfd94dbf6e354be8befc` |
| `gc_11_0_1_mec.bin` | 268160 | `b0a4006b3934adc1d7996e6d901206dea37203b4839debe4a5ed4e393a615cbb` |
| `sdma_6_0_1.bin` | 34560 | `708c2c2c45262c98ebe8e34e32c3f1ce8eb5b007bab560c9ea9b576a8e4d6768` |
| `gc_11_0_1_mes_2.bin` | 266976 | `962f56c7e661479e3cabf89c1fcd6344f10cfa8b8d1f672fc445bb21414c1392` |
| `gc_11_0_1_mes1.bin` | 235600 | `3a8b60ea88b7adbbc71da0ddee0370d5d65c1d66186fd4f4ba9d16a854b24db8` |
| `gc_11_0_1_imu.bin` | 132352 | `ac71f4eec713fc35b4a1fe27531e3eb04edd81eeac2cef64df01ac50d8510805` |
| `gc_11_0_1_rlc.bin` | 157040 | `5f07dc1f0a75ecd9cb56d805ea869184a50ed9e43d811ebf833b8906534650ef` |

A matching size is not enough: the driver uses fixed offsets inside these files.
`python3 -I tools/check_fw_stage_files.py DIR` requires each file's SHA-256 and size, and that AMD's own header describes
the very slices in `fw_stage_bootstrap.cpp`.

## A. Prepare (no GPU access)

1. Done: `stage-fw` has `--stop-after toc|prelude|entries`, `--resume` and `--log FILE`. The log gets one line per step,
   flushed to the disk *before* the step, so the last line names the step a freeze happened in. Tested offline against the
   driver's own state machine.
2. Done: the file check above.
3. Done: the nine files are in the ignored folder `build/8700g/fw`. Git verified them against the release commit, and all
   nine pass the check. Never commit them.
4. Done: the tool is built.

## B. Run

One start of the machine per attempt. Before each: save all work, close other apps, unplug other external drives except
the test stick, keep macOS awake with `caffeinate -dims`, and have the working stick within reach. The commands need the
administrator password, so the owner types them. Collect after each step: the tool's output, `sudo dmesg | grep Phx`, and
the driver's properties from `ioreg`. Give every `stage-fw` and `boot` below `--log FILE`, on the internal disk, and
every `stage-fw` `--fw-dir DIR`.

| Step | Command | What it does to the GPU | Continue only if |
|---|---|---|---|
| B1 | `layout`, `fw-status`, `status` | Nothing written | `geometry_valid=1`, `fb_phys=0x770000000`, `hello_build=36`, `phase=0(idle)`, `state=0(never)` |
| B2 | `stage-fw --stop-after toc` | Copies 2304 bytes into unused graphics memory | `toc_staged=2304`, `last_error=0` |
| B3 **Approve** | `stage-fw --resume --stop-after prelude` | Restarts the PSP's command ring and reserves the memory it asks for (74 MiB) | `phase=2(tmr_ready)`, screen normal; `dmesg` shows `PSP TMR 0x4a00000 bytes at VRAM offset 0x7a00000` |
| B4 **Approve** | `stage-fw --resume --stop-after entries` | PSP verifies and loads the 17 firmware parts | `loaded_mask=0x1ffff`, `last_error=0` |
| B5 **Approve** | `stage-fw --resume` | Starts the RLC and powers the graphics engine | `phase=3(done)`, `stage-fw: ok`, screen normal |
| B6 | wait 10 minutes | Nothing | Temperature and power steady, no errors |
| B7 **Approve** | `boot` | Programs the GART, starts MES, creates the compute and graphics queues | `state=2(succeeded)`, `phase=9`, `phx-startup` has bits `0x7` |
| B8 | wait 30 minutes | Nothing | `debug.phx_pm_dpm_max` > `debug.phx_pm_dpm_min` > 0; `debug.phx_hang_kills`, `debug.phx_soft_resets` and `debug.phx_uma_vram_faults` all 0 |

Do B1 and B2 in the first session. The second repeats B2, then does B3 to B6. The third repeats B2 to B5, then does B7 and
B8. `--resume` works only within one start of the machine.

The boot console was seen at the start of graphics memory, about 4 MiB long. The steps write from 17 MiB up.

- **Never `boot --sdma`.** A similar machine (Ryzen 7 255) reset three times in 45 minutes with SDMA running.
- **Never `claim` in this stage.** It hands the GPU to `PhxAccel`, which is not installed.
- **No sleep** once B3 has run: waking the GPU after this is untested. End each session with a full shutdown.

## Stop and recover

A refused PSP command is logged as `PSP command 0x.. refused, status 0x..` (`sudo dmesg`).

Stop at the first unexpected value, screen fault or error. Do not retry in the same boot: the driver latches a failure
and refuses.

| What happens | Do this |
|---|---|
| A step reports an error, macOS still works | Save the output, then **shut down** (not restart), wait 30 seconds |
| Screen freezes or goes black | Wait 1 minute, hold the power button until off, switch the PSU off for 30 seconds |
| Next start from the test stick fails | Start from the untouched working stick |
| Neither stick starts | PSU off for 1 minute; then BIOS defaults, set again: Resizable BAR off, UMA 4 GiB |

The full power-off matters: a warm restart may leave the GPU's processors holding state from the failed attempt.
Nothing here writes to the BIOS, the boot setup or the macOS disk apart from the log. All loaded firmware lives in graphics
memory and is lost at power-off. A hard power-off can still damage files that are being saved, so close everything first.

## Open risks

- The sequence is proven on Hawk Point `1002:1900` laptops. The 8700G uses the same firmware set, but its BIOS and PSP
  version are unknown to us. This one accepted every file; another BIOS may not. That is a clean stop, not damage.
- The monitor is still driven by the firmware's own setup. Powering the graphics engine did not disturb it at
  1366x768; other modes are untried.
- macOS 26.6.2 is older than the verified 26.7.2.

## Done when

B8 passes on two separate cold starts. It has. Next: [Metal, then display takeover](RYZEN-8700G-DISPLAY-PLAN.md).
