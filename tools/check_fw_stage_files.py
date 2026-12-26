#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Check the linux-firmware files that `phx_boot_bringup stage-fw` loads, before any of them reaches a GPU.

    python3 -I tools/check_fw_stage_files.py DIR

The driver loads fixed slices (src/phxbringup/core/ip/fw_stage_bootstrap.cpp) and the CLI checks only file sizes.
This reads the slice table from that source and requires, for each file: the SHA-256 of the pinned linux-firmware
release, the exact size, and that AMD's own header describes the very slices the driver will send.
Reads files only; never opens the driver. Exit codes: 0 all files good, 1 usage, 75 a file rejected.
"""
import hashlib
import os
from pathlib import Path
import re
import stat
import struct
import sys

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "src/phxbringup/core/ip/fw_stage_bootstrap.cpp"
EX_REJECTED = 75

RELEASE = "20261019"
# SHA-256 of the files in that tag, commit a2dcb924f0897368b0b4f305cbf9808cdda90ce0. A None would reject the file.
PINNED = {
    "psp_13_0_4_toc.bin": (2560, "11e3529d748e2b6b204681183360a6ead80665b8deda996dfcf35973f789fc3d"),
    "gc_11_0_1_pfp.bin": (263424, "449c72cae1c57838185197ad4003aeee7ccbdba892a28bb2624d9e85f57a2df1"),
    "gc_11_0_1_me.bin": (263424, "62c5e749ad848941e5d8b85f66eeb2b969ee82919724dfd94dbf6e354be8befc"),
    "gc_11_0_1_mec.bin": (268160, "b0a4006b3934adc1d7996e6d901206dea37203b4839debe4a5ed4e393a615cbb"),
    "sdma_6_0_1.bin": (34560, "708c2c2c45262c98ebe8e34e32c3f1ce8eb5b007bab560c9ea9b576a8e4d6768"),
    "gc_11_0_1_mes_2.bin": (266976, "962f56c7e661479e3cabf89c1fcd6344f10cfa8b8d1f672fc445bb21414c1392"),
    "gc_11_0_1_mes1.bin": (235600, "3a8b60ea88b7adbbc71da0ddee0370d5d65c1d66186fd4f4ba9d16a854b24db8"),
    "gc_11_0_1_imu.bin": (132352, "ac71f4eec713fc35b4a1fe27531e3eb04edd81eeac2cef64df01ac50d8510805"),
    "gc_11_0_1_rlc.bin": (157040, "5f07dc1f0a75ecd9cb56d805ea869184a50ed9e43d811ebf833b8906534650ef"),
}
TOC = "psp_13_0_4_toc.bin"
TOC_TYPE = 0            # not a LOAD_IP_FW type: the TOC goes to the PSP with its own command
TOC_SLICE = (256, 2304)

COMMON_BYTES = 32


class Rejected(Exception):
    pass


def driver_slices(source=None):
    """{file: {fw_type: (offset, size)}} from the driver's own table, plus the TOC."""
    text = CORE.read_text() if source is None else source
    rows = re.findall(r'\{"(\w+\.bin)",\s*(\d+)u,\s*(\d+)u,\s*0x[0-9a-fA-F]+u,\s*(\d+)u\}', text)
    if len(rows) != 17:
        raise SystemExit(f"{CORE.name}: expected 17 firmware entries, found {len(rows)}")
    out = {TOC: {TOC_TYPE: TOC_SLICE}}
    for name, offset, fw_type, size in rows:
        out.setdefault(name, {})[int(fw_type)] = (int(offset), int(size))
    return out


def header_slices(name, data):
    """The slices AMD's header describes, by PSP type, with the arithmetic of Linux's amdgpu_ucode.c."""
    def u32(offset):
        if offset + 4 > len(data):
            raise Rejected("header is cut off")
        return struct.unpack_from("<I", data, offset)[0]

    if len(data) < COMMON_BYTES:
        raise Rejected("too short for a firmware header")
    total, header_bytes = struct.unpack_from("<II", data, 0)
    major, minor, ip_major, ip_minor = struct.unpack_from("<HHHH", data, 8)
    version, ucode_bytes, array = u32(16), u32(20), u32(24)
    if total != len(data):
        raise Rejected(f"header says {total} bytes, file has {len(data)}")
    f = lambda index: u32(COMMON_BYTES + 4 * index)     # noqa: E731  field after the common header

    def want(*versions):
        if (major, minor) not in versions:
            raise Rejected(f"unsupported header version {major}.{minor}")

    if name == TOC:
        want((1, 0))
        out = {TOC_TYPE: (array, ucode_bytes)}
    elif name.endswith(("_pfp.bin", "_me.bin")):
        want((1, 0))        # 2.0 is the RS64 build of these engines, which needs other PSP types
        out = {2 if name.endswith("_pfp.bin") else 1: (array, ucode_bytes)}
    elif name.endswith("_mec.bin"):
        want((1, 0))
        out = {4: (array, ucode_bytes - 4 * f(2))}      # without the jump table (jt_size, in words)
    elif name.startswith("sdma_"):
        want((2, 0))
        out = {71: (array, f(1)), 72: (f(4), f(5))}
    elif name.endswith(("_mes_2.bin", "_mes1.bin")):
        want((1, 0))
        code, stack = (33, 34) if name.endswith("_mes_2.bin") else (81, 82)
        out = {code: (f(2), f(1)), stack: (f(5), f(4))}
    elif name.endswith("_imu.bin"):
        want((1, 0))
        out = {68: (array, f(0)), 69: (array + f(0), f(2))}
    elif name.endswith("_rlc.bin"):
        want((2, 3), (2, 4))
        # v2.0 has 18 fields, v2.1 adds 13, v2.2 adds 4, v2.3 adds 8.
        out = {8: (array, ucode_bytes), 20: (f(26), f(25)), 21: (f(30), f(29)),
               26: (f(32), f(31)), 48: (f(34), f(33)), 25: (f(38), f(37))}
    else:
        raise Rejected("unknown file")
    return out, f"header {major}.{minor}, ip {ip_major}.{ip_minor}, ucode 0x{version:08x}"


def read_regular(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError as error:
        raise Rejected(error.strerror) from None
    with os.fdopen(fd, "rb") as handle:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise Rejected("not a regular file")
        return handle.read(1 << 20)


def check_file(directory, name, slices, pinned):
    size, digest = pinned[name]
    data = read_regular(Path(directory) / name)
    if len(data) != size:
        raise Rejected(f"size {len(data)}, expected {size}")
    actual = hashlib.sha256(data).hexdigest()
    if digest is None:
        raise Rejected(f"no SHA-256 is recorded for release {RELEASE}; this file has {actual}")
    if actual != digest:
        raise Rejected(f"SHA-256 {actual} is not the one of release {RELEASE}")
    described, info = header_slices(name, data)
    if described != slices[name]:
        for fw_type in sorted(set(described) | set(slices[name])):
            if described.get(fw_type) != slices[name].get(fw_type):
                raise Rejected(f"type {fw_type}: header describes {described.get(fw_type)}, "
                               f"the driver sends {slices[name].get(fw_type)}")
    return info


def check(directory, slices=None, pinned=None, out=sys.stdout):
    slices = driver_slices() if slices is None else slices
    pinned = PINNED if pinned is None else pinned
    if set(slices) != set(pinned):
        raise SystemExit("the driver's file list and the pinned list differ")
    bad = 0
    for name in pinned:
        try:
            print(f"ok       {name}: {check_file(directory, name, slices, pinned)}", file=out)
        except Rejected as why:
            bad += 1
            print(f"REJECTED {name}: {why}", file=out)
    print(f"{len(pinned) - bad} of {len(pinned)} files match linux-firmware {RELEASE} and the driver", file=out)
    return EX_REJECTED if bad else 0


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1].startswith("-"):
        print("usage: check_fw_stage_files.py DIR", file=sys.stderr)
        sys.exit(1)
    sys.exit(check(sys.argv[1]))
