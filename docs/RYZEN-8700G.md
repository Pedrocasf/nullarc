# Ryzen 7 8700G (AM5 desktop)

**Status: experimental.** The port is source changes plus offline tests. Nobody has booted it on an 8700G, so nothing
here is a hardware acceptance claim.

The 8700G carries the same Radeon 780M as the verified laptop (`gfx1103`, 12 CUs) and uses the same firmware set. What
differs is its identity and the desktop platform around it.

| | Verified laptop (8845H) | 8700G |
|---|---|---|
| GPU PCI ID | `1002:1900` | `1002:15bf` rev `0x06` |
| CPU | Family `0x19` model `0x75` | Family `0x19` model `0x75` |
| Display | Internal eDP, 2560×1600 | External HDMI / DisplayPort |
| Power control | Lenovo EC / DYTC | Motherboard firmware |

## What the port changes

- **GPU identity:** the kext reports `0x15bf` in its topology. It used to report `0x1900` for every 780M, and
  `NVMTLDriver` refuses a Vulkan device whose ID differs from the accelerator's, so Metal had no device.
- **Startup:** `phx_v2_startup.py` accepts a `1002:15bf` provider for display takeover.
- **Revision `0x06`:** identified as a 12-CU 780M instead of an 8-CU 760M.
- **Boot console guard:** `PhxBringup` and `PhxAMDFB` refuse to start when the firmware console reaches the PSP ring at
  VRAM offset `0x1100000`. 2560×1600 fits; 3440×1440 and 3840×2160 do not.

## Firmware settings

- **Resizable BAR: disabled.** Bring-up requires a BAR0 of exactly 256 MiB and refuses anything else.
- **UMA frame buffer size: 4 GiB** with 32 GiB of RAM or more, 2 GiB with 16 GiB.
- **Integrated graphics as the primary display**, with the monitor on the motherboard output.
- **OpenCore `UEFI → Output → Resolution`:** 2560×1600 or smaller. The driver keeps the mode the firmware lit, so this is
  also the desktop resolution. Larger modes need the VRAM layout moved first.

Do not install `SSDT-DYTC-50W.aml`, and do not use the ThinkBook power profile. Pass `--chassis generic` to
`tools/nullarc_power_profile.py`.

## Check a configuration offline

```sh
python3 tools/nullarc_probe_hw.py --simulate --pci-id 0x15bf --rev-id 0x06 \
    --vram-mib 4096 --bar0-mib 256 --ram-gib 32 --console 2560x1440
```

`bringup_blockers` must be empty.

## Unproven on hardware

Test in this order, with a bootable recovery EFI at hand and owner approval for each step:

1. `PhxBringup` attaches; `phx-fb-mc-base` is `0x8000000000` and the BAR0 length is 256 MiB.
2. PSP, MES and SMU start. The SMU driver interface version must be 8; other AGESA firmware may differ and is refused.
3. The monitor is driven by OTG0/HUBP0. The driver assumes this, and an external output may be lit on another pipe.
   Keep `debug.phxfb_zerocopy=0` and `debug.phxfb_hwcursor=0` until this is confirmed.
4. `PhxAMDFB` takes over. It still describes the display as built-in, and there is no hotplug or mode switching, so leave
   the monitor connected and powered.
5. RADV reports `1002:15bf` and Metal creates a device.
6. VCN decode, GFXOFF and sleep, each on its own.
