#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""check_fw_stage_files.py against synthetic files whose headers describe the driver's slices. No AMD firmware."""
import hashlib
import importlib.util
import io
import os
from pathlib import Path
import re
import struct
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("check_fw", ROOT / "tools/check_fw_stage_files.py")
fw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fw)

SLICES = fw.driver_slices()
RLC = SLICES["gc_11_0_1_rlc.bin"]


def synthetic(name):
    """A file of the pinned size whose header is laid out as amdgpu_ucode.h has it."""
    size = fw.PINNED[name][0]
    s = SLICES[name]
    version, ucode, fields = (1, 0), size - 256, []
    if name.endswith("_mec.bin"):
        fields = [0, 0, (size - 256 - s[4][1]) // 4]
    elif name.startswith("sdma_"):
        version, fields = (2, 0), [0, s[71][1], 0, 0, s[72][0], s[72][1], 0, 0]
    elif "_mes" in name:
        code, stack = (33, 34) if "_mes_2" in name else (81, 82)
        fields = [0, s[code][1], s[code][0], 0, s[stack][1], s[stack][0], 0, 0, 0, 0]
    elif name.endswith("_imu.bin"):
        fields = [s[68][1], 0, s[69][1], 0]
    elif name.endswith("_rlc.bin"):
        version, ucode = (2, 3), s[8][1]
        pair = lambda t: [s[t][1], s[t][0]]     # noqa: E731
        fields = [0] * 18 + [0] * 5 + [0, 0] + pair(20) + [0, 0] + pair(21) + pair(26) + pair(48)
        fields += [0, 0] + pair(25) + [0, 0, 0, 0]
    head = struct.pack("<IIHHHHIIII", size, 32 + 4 * len(fields), *version, 11, 0, 1, ucode, 256, 0)
    head += struct.pack(f"<{len(fields)}I", *fields)
    return head + bytes((i * 7) & 0xFF for i in range(size - len(head)))


class CheckFwStageFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.pinned = {}
        for name in fw.PINNED:
            self.put(name, synthetic(name))

    def put(self, name, data):
        """Write and re-pin, so a test reaches the header checks behind the SHA-256."""
        (self.dir / name).write_bytes(data)
        self.pinned[name] = (fw.PINNED[name][0], hashlib.sha256(data).hexdigest())

    def run_check(self, pinned=None):
        out = io.StringIO()
        rc = fw.check(self.dir, pinned=self.pinned if pinned is None else pinned, out=out)
        return rc, out.getvalue()

    def assertRejected(self, name, text):
        rc, out = self.run_check()
        self.assertEqual(75, rc, out)
        self.assertRegex(out, rf"REJECTED {re.escape(name)}: .*{text}")
        self.assertIn("8 of 9 files", out)

    def test_good_files_pass(self):
        rc, out = self.run_check()
        self.assertEqual(0, rc, out)
        self.assertIn("9 of 9 files", out)

    def test_other_content_of_the_right_size_is_rejected(self):
        path = self.dir / "gc_11_0_1_me.bin"
        data = bytearray(path.read_bytes())
        data[-1] ^= 1
        path.write_bytes(data)
        self.assertRejected("gc_11_0_1_me.bin", "SHA-256")

    def test_missing_digest_is_rejected_and_reported(self):
        name = "gc_11_0_1_mec.bin"
        digest = self.pinned[name][1]
        self.pinned[name] = (fw.PINNED[name][0], None)
        self.assertRejected(name, f"no SHA-256 is recorded.*{digest}")

    def test_moved_slice_is_rejected_for_every_file(self):
        """Shift each header field the check relies on, one at a time."""
        fields = {"psp_13_0_4_toc.bin": [20, 24], "gc_11_0_1_pfp.bin": [20, 24], "gc_11_0_1_me.bin": [20, 24],
                  "gc_11_0_1_mec.bin": [20, 24, 40], "sdma_6_0_1.bin": [24, 36, 48, 52],
                  "gc_11_0_1_mes_2.bin": [36, 40, 48, 52], "gc_11_0_1_mes1.bin": [36, 40, 48, 52],
                  "gc_11_0_1_imu.bin": [24, 32, 40],
                  "gc_11_0_1_rlc.bin": [20, 24, 132, 136, 148, 152, 156, 160, 164, 168, 180, 184]}
        self.assertEqual(set(fw.PINNED), set(fields))
        for name, offsets in fields.items():
            for offset in offsets:
                with self.subTest(name=name, offset=offset):
                    data = bytearray(synthetic(name))
                    struct.pack_into("<I", data, offset, struct.unpack_from("<I", data, offset)[0] + 16)
                    self.put(name, data)
                    self.assertRejected(name, "header describes")
            self.put(name, synthetic(name))

    def test_rs64_and_wrong_total_size_are_rejected(self):
        data = bytearray(synthetic("gc_11_0_1_pfp.bin"))
        struct.pack_into("<HH", data, 8, 2, 0)
        self.put("gc_11_0_1_pfp.bin", data)
        self.assertRejected("gc_11_0_1_pfp.bin", "header version 2.0")
        self.put("gc_11_0_1_pfp.bin", synthetic("gc_11_0_1_pfp.bin"))
        data = bytearray(synthetic("sdma_6_0_1.bin"))
        struct.pack_into("<I", data, 0, 1)
        self.put("sdma_6_0_1.bin", data)
        self.assertRejected("sdma_6_0_1.bin", "header says 1 bytes")

    def test_short_missing_symlink_and_fifo_are_rejected(self):
        name = "gc_11_0_1_imu.bin"
        path = self.dir / name
        good = path.read_bytes()
        path.write_bytes(good[:-1])
        self.assertRejected(name, "size 132351")
        path.unlink()
        self.assertRejected(name, "No such file")
        (self.dir / "real").write_bytes(good)
        path.symlink_to(self.dir / "real")
        self.assertRejected(name, "symbolic links")
        path.unlink()
        os.mkfifo(path)
        self.assertRejected(name, "not a regular file")

    def test_pins_agree_with_the_cli_and_the_driver_table_agrees_with_it(self):
        text = (ROOT / "tools/phxctl/phx_boot_bringup.c").read_text()
        sizes = {n: int(s) for n, s in re.findall(r'\{"(\w+\.bin)", (\d+)u\}', text)}
        self.assertEqual({n: s for n, (s, _) in fw.PINNED.items()}, sizes)
        names = dict(zip(re.search(r"enum \{ (FF_TOC.*?), FF_COUNT", text)[1].replace(" = 0", "").split(", "), sizes))
        cli = {fw.TOC: {fw.TOC_TYPE: fw.TOC_SLICE}}
        for f, off, kind, size in re.findall(r"\{(FF_\w+),\s*(\d+)u,\s*(\d+)u,\s*0x\w+u,\s*(\d+)u\}", text):
            cli.setdefault(names[f], {})[int(kind)] = (int(off), int(size))
        self.assertEqual(SLICES, cli)


if __name__ == "__main__":
    unittest.main()
