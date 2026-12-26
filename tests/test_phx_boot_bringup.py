#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""phx_boot_bringup against a fake PhxBringup connection: selector 128 with exactly two scalars (op, flags),
selector 129 with three scalars plus at most 4 KiB of structure input, and argument/firmware checks before I/O."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / 'tools/phxctl'

FAKE_IOKIT = r'''
#include <IOKit/IOKitLib.h>
#include <mach/mach.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

static FILE *log(void) { return fopen(getenv("EVENTS"), "a"); }

io_service_t IOServiceGetMatchingService(mach_port_t port, CFDictionaryRef matching) { return 1; }
CFMutableDictionaryRef IOServiceMatching(const char *name) { return NULL; }
kern_return_t IOServiceOpen(io_service_t service, task_t task, uint32_t type, io_connect_t *c) { *c = 1; return 0; }
kern_return_t IOServiceClose(io_connect_t c) { return 0; }
kern_return_t IOObjectRelease(io_object_t o) { return 0; }
kern_return_t IOConnectCallScalarMethod(mach_port_t c, uint32_t sel, const uint64_t *in, uint32_t nin,
                                        uint64_t *out, uint32_t *nout)
{
    FILE *f = log();
    if (!f) return kIOReturnError;
    fprintf(f, "call %u nin=%u", sel, nin);
    for (uint32_t i = 0; i < nin; i++) fprintf(f, " %llu", (unsigned long long)in[i]);
    fputc('\n', f);
    fclose(f);
    if (sel == 0) {
        out[0] = 0x00010000; out[1] = 36; out[2] = 0; out[3] = 0; *nout = 4;
        return getenv("FAKE_HELLO_KR") ? (kern_return_t)strtoul(getenv("FAKE_HELLO_KR"), NULL, 0) : 0;
    }
    kern_return_t kr = getenv("FAKE_KR") ? (kern_return_t)strtoul(getenv("FAKE_KR"), NULL, 0) : 0;
    if (kr) return kr;
    /* geometry/status words: distinguishable per slot */
    for (int i = 0; i < 8; i++) out[i] = (uint64_t)(0x1000 + i + (in[0] == 0 ? 0 : 0));
    if (in[0] == 0) {   /* layout */
        out[0] = 0x8000000000ull; out[1] = 0x780000000ull; out[2] = 0x100000000ull;
        out[3] = 0x10000000ull; out[4] = 0x782400000ull; out[5] = 0x782440000ull;
        out[6] = 0x788000000ull; out[7] = 1;
    } else if (in[0] == 3 || in[0] == 1) {   /* status / bootstrap reply */
        out[0] = 2; out[1] = 9; out[2] = 10; out[3] = 20; out[4] = 4; out[5] = 0x1b; out[6] = 3; out[7] = 1;
    }
    *nout = 8;
    f = log();
    fprintf(f, "out"); for (int i = 0; i < 8; i++) fprintf(f, " %llu", (unsigned long long)out[i]);
    fputc('\n', f); fclose(f);
    return 0;
}
static uint32_t fnv1a(const void *p, size_t n)
{
    const unsigned char *b = (const unsigned char *)p;
    uint32_t h = 2166136261u;
    for (size_t i = 0; i < n; i++) { h ^= b[i]; h *= 16777619u; }
    return h;
}
kern_return_t IOConnectCallMethod(mach_port_t c, uint32_t sel, const uint64_t *in, uint32_t nin,
                                  const void *inStruct, size_t inSize, uint64_t *out, uint32_t *nout,
                                  void *outStruct, size_t *outSize)
{
    (void)c; (void)outStruct; (void)outSize;
    FILE *f = log();
    if (!f) return kIOReturnError;
    if (sel != 129 || nin != 3 || !in) {
        fprintf(f, "badmethod %u %u\n", sel, nin);
        fclose(f);
        return kIOReturnBadArgument;
    }
    fprintf(f, "fw %u %u %u %u %zu %08x\n", (unsigned)in[0], (unsigned)in[1], (unsigned)in[2],
            nin, inSize, inSize ? fnv1a(inStruct, inSize) : 0u);
    fclose(f);
    kern_return_t kr = getenv("FAKE_FW_KR") ? (kern_return_t)strtoul(getenv("FAKE_FW_KR"), NULL, 0) : 0;
    if (kr) return kr;
    for (int i = 0; i < 8; i++) out[i] = 0;
    if (in[0] == 5 || in[0] == 4) {   /* STATUS / FINALIZE */
        out[0] = 3; out[1] = 0x1ffffu; out[2] = 1; out[3] = 5; out[4] = 0; out[5] = 2304; out[6] = 17;
    } else {
        out[0] = 2; out[1] = 0; out[2] = 1; out[3] = in[0]; out[4] = 0; out[5] = 2304; out[6] = 0;
    }
    *nout = 8;
    return 0;
}
'''


# Selector 129 as the kernel answers it: the real core state machine, with recording hardware. The driver outlives the
# tool, so calls are journalled and each new process replays them first.
CORE_IOKIT = r'''
#include <IOKit/IOKitLib.h>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include "fw_stage_bootstrap.h"
using namespace phx;
using namespace phx::ip;

static bool replaying;
static const char *failAt;      // hardware call that fails
static uint32_t fnv(const void *p, uint32_t n)
{
    uint32_t h = 2166136261u;
    for (uint32_t i = 0; i < n; i++) { h ^= static_cast<const uint8_t *>(p)[i]; h *= 16777619u; }
    return h;
}
static uint32_t logLines()
{
    FILE *f = getenv("LOGFILE") ? fopen(getenv("LOGFILE"), "r") : nullptr;
    uint32_t n = 0;
    for (int c; f && (c = fgetc(f)) != EOF;) n += c == '\n';
    if (f) fclose(f);
    return n;
}
struct Hw : FwStageIo {
    Status hit(const char *what, uint64_t a = 0, uint64_t b = 0) {
        if (!replaying) {
            FILE *f = fopen(getenv("TRACE"), "a");
            fprintf(f, "%s %llx %llx log=%u\n", what, (unsigned long long)a, (unsigned long long)b, logLines());
            fclose(f);
        }
        return failAt && !strcmp(failAt, what) ? Status::Timeout : Status::Ok;
    }
    Status writeFwBuf(uint32_t o, const void *d, uint32_t n) override { return hit("write", o, d ? fnv(d, n) : 0); }
    Status pspDestroy() override { return hit("destroy"); }
    Status pspCreate(uint32_t n) override { return hit("create", n); }
    Status pspLoadToc(uint64_t mc, uint32_t n, uint32_t *tmr) override { *tmr = 0x4A00000; return hit("toc", mc, n); }
    Status pspSetupTmr(uint64_t mc, uint32_t, uint64_t pa) override { return hit("tmr", mc, pa); }
    Status pspLoadIpFw(uint32_t t, uint64_t mc, uint32_t) override { return hit("load", t, mc); }
    Status pspAutoloadRlc() override { return hit("rlc"); }
    Status smuSend(uint32_t m, uint32_t p) override { return hit("smu", m, p); }
    void delayMs(uint32_t ms) override { hit("delay", ms); }
};
static Hw hw;
static FwStageBootstrap core;

static Status apply(uint32_t op, uint32_t a, uint32_t b, const void *data, uint32_t len)
{
    if (op == 1) return core.stageChunk(a, b, data, len);
    if (op == 2) return core.prelude();
    if (op == 3) return core.loadEntry(a);
    if (op == 4) return core.finalize();
    return Status::BadArgument;
}
static void restore()
{
    static bool done;
    if (done) return;
    done = true;
    FwStageGeometry g{};
    g.mcBase = 0x8000000000ull; g.fbPhys = 0x770000000ull; g.fbBytes = 0x100000000ull;
    g.apertureBytes = getenv("BAD_GEOMETRY") ? 0x20000000ull : 0x10000000ull;
    (void)core.init(&hw, g);
    replaying = true;
    FILE *f = fopen(getenv("JOURNAL"), "r");
    static uint8_t zero[4096];
    char fail[16];
    for (unsigned op, a, b, n; f && fscanf(f, "%u %u %u %u %15s", &op, &a, &b, &n, fail) == 5;) {
        failAt = strcmp(fail, "-") ? fail : nullptr;
        (void)apply(op, a, b, zero, n);
    }
    if (f) fclose(f);
    replaying = false;
    failAt = getenv("FAIL_AT");
}
extern "C" {
io_service_t IOServiceGetMatchingService(mach_port_t, CFDictionaryRef) { return 1; }
CFMutableDictionaryRef IOServiceMatching(const char *) { return nullptr; }
kern_return_t IOServiceOpen(io_service_t, task_t, uint32_t, io_connect_t *c) { *c = 1; return 0; }
kern_return_t IOServiceClose(io_connect_t) { return 0; }
kern_return_t IOObjectRelease(io_object_t) { return 0; }
kern_return_t IOConnectCallScalarMethod(mach_port_t, uint32_t, const uint64_t *, uint32_t, uint64_t *out, uint32_t *)
{
    out[0] = 0x00010000; out[1] = 36;
    return 0;
}
kern_return_t IOConnectCallMethod(mach_port_t, uint32_t sel, const uint64_t *in, uint32_t nin, const void *data,
                                  size_t len, uint64_t *out, uint32_t *, void *, size_t *)
{
    if (sel != 129 || nin != 3) return kIOReturnBadArgument;
    restore();
    Status s = Status::Ok;
    if (in[0] != 5) {
        static int calls;
        if (getenv("DIE_AT") && ++calls == atoi(getenv("DIE_AT"))) _exit(99);   // the machine freezes here
        FILE *f = fopen(getenv("JOURNAL"), "a");
        fprintf(f, "%u %u %u %zu %s\n", (unsigned)in[0], (unsigned)in[1], (unsigned)in[2], len, failAt ? failAt : "-");
        fclose(f);
        s = core.geometryValid() ? apply(in[0], in[1], in[2], data, len) : Status::Unsupported;
    }
    out[0] = (uint64_t)core.phase(); out[1] = core.loadedMask(); out[2] = core.geometryValid();
    out[3] = core.lastStep(); out[4] = (uint64_t)core.lastError(); out[5] = core.tocStaged();
    out[6] = core.loadedEntries(); out[7] = 0;
    switch (s) {
    case Status::Ok: return 0;
    case Status::Busy: return kIOReturnExclusiveAccess;
    case Status::BadArgument: return kIOReturnBadArgument;
    case Status::Unsupported: return kIOReturnUnsupported;
    case Status::NotReady: return kIOReturnNotReady;
    default: return kIOReturnTimeout;
    }
}
}
'''


FW_FILES = {
    'psp_13_0_4_toc.bin': 2560,
    'gc_11_0_1_pfp.bin': 263424,
    'gc_11_0_1_me.bin': 263424,
    'gc_11_0_1_mec.bin': 268160,
    'sdma_6_0_1.bin': 34560,
    'gc_11_0_1_mes_2.bin': 266976,
    'gc_11_0_1_mes1.bin': 235600,
    'gc_11_0_1_imu.bin': 132352,
    'gc_11_0_1_rlc.bin': 157040,
}
# (file, fileOffset, fwType, bufOffset, size) in bringup5.sh `L` order.
FW_ENTRIES = [
    ('gc_11_0_1_pfp.bin', 256, 2, 0x000000, 263168),
    ('gc_11_0_1_me.bin', 256, 1, 0x100000, 263168),
    ('gc_11_0_1_mec.bin', 256, 4, 0x200000, 267008),
    ('sdma_6_0_1.bin', 256, 71, 0x380000, 17408),
    ('sdma_6_0_1.bin', 17664, 72, 0x3C0000, 16896),
    ('gc_11_0_1_mes_2.bin', 256, 33, 0x400000, 135648),
    ('gc_11_0_1_mes_2.bin', 135904, 34, 0x440000, 131072),
    ('gc_11_0_1_mes1.bin', 256, 81, 0x480000, 104272),
    ('gc_11_0_1_mes1.bin', 104528, 82, 0x4C0000, 131072),
    ('gc_11_0_1_imu.bin', 256, 68, 0x500000, 66048),
    ('gc_11_0_1_imu.bin', 66304, 69, 0x600000, 66048),
    ('gc_11_0_1_rlc.bin', 25344, 20, 0x700000, 2560),
    ('gc_11_0_1_rlc.bin', 27904, 21, 0x720000, 21104),
    ('gc_11_0_1_rlc.bin', 49008, 26, 0x800000, 66048),
    ('gc_11_0_1_rlc.bin', 115056, 48, 0x840000, 33280),
    ('gc_11_0_1_rlc.bin', 148336, 25, 0x880000, 8704),
    ('gc_11_0_1_rlc.bin', 256, 8, 0x300000, 25088),
]
FW_TOC_OFFSET = 256
FW_TOC_SIZE = 2304
FW_CHUNK = 4096


def fnv1a(data):
    h = 2166136261
    for b in data:
        h = ((h ^ b) * 16777619) & 0xffffffff
    return h


def fw_bytes(name, index):
    size = FW_FILES[name]
    return bytes(((i * 31) + index * 17) & 0xff for i in range(size))


def write_fw_dir(directory, omit=None, mutate=None):
    directory.mkdir(parents=True, exist_ok=True)
    for index, (name, size) in enumerate(FW_FILES.items()):
        if name == omit:
            continue
        data = fw_bytes(name, index) if mutate is None else mutate(name, fw_bytes(name, index))
        if data is not None:
            (directory / name).write_bytes(data)
    return directory


def expected_stage_calls():
    """The exact selector 129 call sequence for one successful stage-fw: (op, arg0, arg1, len, hash)."""
    data = {name: fw_bytes(name, i) for i, name in enumerate(FW_FILES)}
    out = []
    def chunks(slot, blob):
        for off in range(0, len(blob), FW_CHUNK):
            part = blob[off:off + FW_CHUNK]
            out.append((1, slot, off, len(part), fnv1a(part)))
    chunks(0, data['psp_13_0_4_toc.bin'][FW_TOC_OFFSET:FW_TOC_OFFSET + FW_TOC_SIZE])
    out.append((2, 0, 0, 0, 0))
    for index, (name, offset, _fwtype, _bufoff, size) in enumerate(FW_ENTRIES):
        chunks(index + 1, data[name][offset:offset + size])
        out.append((3, index, 0, 0, 0))
    out.append((4, 0, 0, 0, 0))
    return out


class PhxBootBringupCli(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = Path(tempfile.mkdtemp())
        compiler = shutil.which('clang') or shutil.which('cc')
        if not compiler:
            raise RuntimeError('C compiler required for CLI regression tests')
        (cls.base / 'fake.c').write_text(FAKE_IOKIT)
        subprocess.run([compiler, '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror', '-c',
                        str(TOOLS / 'phx_boot_bringup.c'), '-o', str(cls.base / 'tool.o')],
                       check=True, capture_output=True, text=True)
        subprocess.run([compiler, '-std=gnu11', '-O2', '-w', '-framework', 'IOKit', str(cls.base / 'fake.c'),
                        str(cls.base / 'tool.o'), '-o', str(cls.base / 'phx_boot_bringup')],
                       check=True, capture_output=True, text=True)
        cls.events = cls.base / 'events'

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.base, ignore_errors=True)

    def run_cli_raw(self, args, **env):
        self.events.write_text('')
        result = subprocess.run([str(self.base / 'phx_boot_bringup')] + args, capture_output=True, text=True,
                                timeout=30, env=dict(os.environ, EVENTS=str(self.events), **env))
        lines = self.events.read_text().splitlines()
        calls = [line.split() for line in lines if line.startswith('call ')]
        fw = [line.split() for line in lines if line.startswith('fw ')]
        return result, calls, fw

    def run_cli(self, args, **env):
        result, calls, _fw = self.run_cli_raw(args, **env)
        return result, calls

    def test_bad_arguments_never_reach_io(self):
        for args in (['bogus'], ['layout', 'extra'], ['status', '1'], ['claim', '1'], ['boot', '--bogus'],
                     [], ['stage-fw'], ['stage-fw', '--fw-dir'], ['stage-fw', '--fw-dir', '/tmp', '--x'],
                     ['stage-fw', '--fw-dir', '/a', '--fw-dir', '/b'], ['fw-status', 'extra'],
                     ['stage-fw', '--resume'], ['stage-fw', '--fw-dir', '/a', '--stop-after'],
                     ['stage-fw', '--fw-dir', '/a', '--stop-after', 'finalize'],
                     ['stage-fw', '--fw-dir', '/a', '--stop-after', ''],
                     ['stage-fw', '--fw-dir', '/a', '--stop-after', 'toc', '--stop-after', 'toc'],
                     ['stage-fw', '--fw-dir', '/a', '--resume', '--resume'], ['boot', '--log'],
                     ['boot', '--resume'], ['boot', '--log', '/a', '--log', '/b'], ['status', '--log', '/a']):
            result, calls = self.run_cli(args)
            self.assertEqual(1, result.returncode, (args, result.stdout, result.stderr))
            self.assertEqual([], calls, args)

    def test_layout_op_is_read_only_with_two_scalars(self):
        result, calls = self.run_cli(['layout'])
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(2, len(calls))
        self.assertEqual(['call', '0', 'nin=2', '1', '256'], calls[0])          # HELLO ABI 1 + MINOR
        self.assertEqual(['call', '128', 'nin=2', '0', '0'], calls[1])          # op LAYOUT, flags 0
        self.assertIn('geometry_valid=1', result.stdout)
        self.assertIn('mc_base=0x8000000000', result.stdout)

    def test_boot_and_sdma_flag(self):
        result, calls = self.run_cli(['boot'])
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(['call', '128', 'nin=2', '1', '0'], calls[1])
        self.assertIn('state=2(succeeded)', result.stdout)
        self.assertIn('boot: ok', result.stdout)
        result, calls = self.run_cli(['boot', '--sdma'])
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(['call', '128', 'nin=2', '1', '1'], calls[1])          # UNHALT_SDMA

    def test_claim_and_status_ops(self):
        result, calls = self.run_cli(['claim'])
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(['call', '128', 'nin=2', '2', '0'], calls[1])
        self.assertIn('claim: ok', result.stdout)
        result, calls = self.run_cli(['status'])
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(['call', '128', 'nin=2', '3', '0'], calls[1])
        self.assertIn('phase=9', result.stdout)

    def test_fw_status_is_read_only_with_three_scalars_and_no_struct(self):
        result, calls, fw = self.run_cli_raw(['fw-status'])
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual([['call', '0', 'nin=2', '1', '256']], calls)
        self.assertEqual([['fw', '5', '0', '0', '3', '0', '00000000']], fw)
        self.assertIn('phase=3(done)', result.stdout)
        self.assertIn('loaded_mask=0x1ffff', result.stdout)
        self.assertIn('loaded_entries=17', result.stdout)
        self.assertIn('geometry_valid=1', result.stdout)
        self.assertIn('toc_staged=2304', result.stdout)
        self.assertIn('last_step=5', result.stdout)
        self.assertIn('last_error=0', result.stdout)

    def test_stage_fw_stages_the_fixed_files_in_bringup5_order(self):
        fwdir = write_fw_dir(self.base / 'fw-valid')
        result, calls, fw = self.run_cli_raw(['stage-fw', '--fw-dir', str(fwdir)])
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual([['call', '0', 'nin=2', '1', '256']], calls)   # no selector 128 on this command
        parsed = [(int(f[1]), int(f[2]), int(f[3]), int(f[5]), int(f[6], 16)) for f in fw]
        self.assertEqual(expected_stage_calls(), parsed)
        self.assertNotIn('badmethod', self.events.read_text())
        self.assertIn('stage-fw: ok', result.stdout)
        self.assertIn('phase=3(done)', result.stdout)
        self.assertIn('loaded_entries=17', result.stdout)

    def test_stage_fw_rejects_symlinks_short_padded_and_missing_files_before_io(self):
        cases = []
        # symlink in place of one firmware file
        d = write_fw_dir(self.base / 'fw-symlink', omit='sdma_6_0_1.bin')
        (d / 'sdma_6_0_1.bin').symlink_to(d / 'gc_11_0_1_pfp.bin')
        cases.append(('symlink', d))
        # short file
        d = write_fw_dir(self.base / 'fw-short', mutate=lambda n, b: b[:-1] if n == 'gc_11_0_1_imu.bin' else b)
        cases.append(('short', d))
        # padded/wrong size
        d = write_fw_dir(self.base / 'fw-padded', mutate=lambda n, b: b + b'\0' if n == 'gc_11_0_1_rlc.bin' else b)
        cases.append(('padded', d))
        # missing file
        d = write_fw_dir(self.base / 'fw-missing', omit='gc_11_0_1_mes1.bin')
        cases.append(('missing', d))
        # gc_11_0_1_mec.bin truncated to the pre-fix 267264 B (the live EX_FW_REJECTED regression)
        d = write_fw_dir(self.base / 'fw-mec-old-size',
                         mutate=lambda n, b: b[:267264] if n == 'gc_11_0_1_mec.bin' else b)
        cases.append(('mec-267264', d))
        # gc_11_0_1_mec.bin padded one byte past the real 268160 B
        d = write_fw_dir(self.base / 'fw-mec-padded',
                         mutate=lambda n, b: b + b'\0' if n == 'gc_11_0_1_mec.bin' else b)
        cases.append(('mec-padded', d))
        for label, directory in cases:
            result, calls, fw = self.run_cli_raw(['stage-fw', '--fw-dir', str(directory)])
            self.assertEqual(75, result.returncode, (label, result.stdout, result.stderr))
            self.assertEqual([], calls, label)
            self.assertEqual([], fw, label)
            self.assertNotIn('ok', result.stdout, label)
            self.assertNotIn('stage-fw: ok', result.stdout, label)

    def test_stage_fw_maps_selector_129_refusals(self):
        fwdir = write_fw_dir(self.base / 'fw-refusal')
        result, _calls, fw = self.run_cli_raw(['stage-fw', '--fw-dir', str(fwdir)], FAKE_FW_KR='0xe00002c1')
        self.assertEqual(77, result.returncode, result.stderr)
        self.assertIn('not root', result.stderr)
        self.assertEqual(1, len(fw))                    # refused on the first TOC chunk
        for code in ('0xe00002c2', '0xe00002c7', '0xe00002d5', '0xe00002c9'):
            result, _calls, _fw = self.run_cli_raw(['fw-status'], FAKE_FW_KR=code)
            self.assertEqual(74, result.returncode, code)
            self.assertNotIn('ok', result.stdout)

    def test_refusals_map_to_exit_codes(self):
        result, _ = self.run_cli(['boot'], FAKE_KR='0xe00002c1')
        self.assertEqual(77, result.returncode)
        self.assertIn('not root', result.stderr)
        for code in ('0xe00002c2', '0xe00002c7', '0xe00002d5', '0xe00002c9'):
            result, _ = self.run_cli(['boot'], FAKE_KR=code)
            self.assertEqual(74, result.returncode, code)
            self.assertNotIn('ok', result.stdout)


class StageFwAgainstTheCore(unittest.TestCase):
    """--stop-after, --resume and --log against the kernel's own state machine."""

    @classmethod
    def setUpClass(cls):
        cls.base = Path(tempfile.mkdtemp())
        cls.addClassCleanup(shutil.rmtree, cls.base, ignore_errors=True)
        core = ROOT / 'src/phxbringup/core'
        (cls.base / 'fake.cpp').write_text(CORE_IOKIT)
        sanitize = ['-g', '-fsanitize=address,undefined', '-fno-sanitize-recover=all']
        subprocess.run(['clang', '-std=gnu11', '-O1', *sanitize, '-Wall', '-Wextra', '-Werror', '-c',
                        str(TOOLS / 'phx_boot_bringup.c'), '-o', str(cls.base / 'tool.o')], check=True)
        subprocess.run(['clang++', '-std=c++17', '-O1', *sanitize, '-w', f'-I{core}', f'-I{core}/ip',
                        str(cls.base / 'fake.cpp'), str(core / 'ip/fw_stage_bootstrap.cpp'),
                        str(cls.base / 'tool.o'), '-framework', 'CoreFoundation', '-framework', 'IOKit',
                        '-o', str(cls.base / 'tool')], check=True)
        cls.fw = write_fw_dir(cls.base / 'fw')

    def setUp(self):
        self.boot = Path(tempfile.mkdtemp(dir=self.base))       # one directory is one boot of the machine
        self.log = self.boot / 'log'

    def run_tool(self, *args, log=True, **env):
        args = ['stage-fw', '--fw-dir', str(self.fw), *args] + (['--log', str(self.log)] if log else [])
        return subprocess.run([str(self.base / 'tool'), *args], capture_output=True, text=True, timeout=60,
                              env=dict(os.environ, JOURNAL=str(self.boot / 'journal'), TRACE=str(self.boot / 'trace'),
                                       LOGFILE=str(self.log), **env))

    def ok(self, *args, **kw):
        result = self.run_tool(*args, **kw)
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        return result.stdout

    def trace(self):
        path = self.boot / 'trace'
        return [line.rsplit(' ', 1) for line in path.read_text().splitlines()] if path.exists() else []

    def ops(self):
        return [op for op, _ in self.trace()]

    def log_text(self):
        return [line.split(' ', 1)[1] for line in self.log.read_text().splitlines()]

    def test_stopped_and_resumed_run_equals_one_run(self):
        self.ok(log=False)
        whole = self.ops()
        self.setUp()
        out = self.ok('--stop-after', 'toc')
        self.assertIn('phase=0(idle)', out)
        self.assertIn('toc_staged=2304', out)
        self.assertEqual(['write'], [op.split()[0] for op in self.ops()])       # nothing but unused VRAM
        out = self.ok('--resume', '--stop-after', 'prelude')
        self.assertIn('phase=2(tmr_ready)', out)
        self.assertEqual(['write', 'destroy', 'create', 'toc', 'tmr'], [op.split()[0] for op in self.ops()])
        out = self.ok('--resume', '--stop-after', 'entries')
        self.assertIn('loaded_mask=0x1ffff', out)
        self.assertNotIn('rlc', ' '.join(self.ops()))
        self.assertNotIn('smu', ' '.join(self.ops()))
        out = self.ok('--resume')
        self.assertIn('phase=3(done)', out)
        self.assertIn('stage-fw: ok', out)
        self.assertEqual(whole, self.ops())

    def test_resume_on_a_fresh_boot_is_a_whole_run(self):
        self.assertIn('stage-fw: ok', self.ok('--resume'))

    def test_each_step_is_logged_before_it_touches_hardware(self):
        self.ok()
        log = self.log_text()
        self.assertEqual('stage-fw begin resume=0 stop-after=none', log[0])
        self.assertEqual('stage-fw end exit=0', log[-1])
        expected = {'destroy': 'prelude', 'create': 'prelude', 'toc': 'prelude', 'tmr': 'prelude', 'rlc': 'finalize',
                    'smu': 'finalize', 'delay': 'finalize'}
        loads = 0
        for op, lines in self.trace():
            kind, last = op.split()[0], log[int(lines.split('=')[1]) - 1]
            if kind == 'load':
                self.assertTrue(last.startswith(f'load entry {loads} '), last)
                loads += 1
            elif kind == 'write':
                self.assertTrue(last.startswith(f'load entry {loads} ') or last == 'copy toc', last)
            else:
                self.assertTrue(last.startswith(expected[kind]), (op, last))
        self.assertEqual(17, loads)

    def test_a_freeze_leaves_its_step_as_the_last_line(self):
        self.assertEqual(99, self.run_tool(DIE_AT='2').returncode)              # TOC chunk, then the prelude
        self.assertEqual('prelude: psp ring, toc, tmr', self.log_text()[-1])

    def test_failure_stops_and_cannot_be_resumed(self):
        for call in ('write', 'destroy', 'tmr', 'load', 'rlc', 'smu'):
            with self.subTest(call=call):
                self.setUp()
                self.assertEqual(74, self.run_tool(FAIL_AT=call).returncode)
                self.assertEqual(call, self.ops()[-1].split()[0])
                self.assertEqual('stage-fw end exit=74', self.log_text()[-1])
                before = self.ops()
                result = self.run_tool('--resume')
                self.assertEqual(74, result.returncode)
                self.assertIn('failed in this boot', result.stderr)
                self.assertEqual(before, self.ops())

    def test_half_copied_entry_cannot_be_resumed(self):
        self.assertEqual(99, self.run_tool(DIE_AT='5').returncode)              # inside entry 0
        before = self.ops()
        result = self.run_tool('--resume')
        self.assertEqual(74, result.returncode)
        self.assertIn('cut off while copying', result.stderr)
        self.assertEqual(before, self.ops())

    def test_nothing_runs_twice(self):
        self.ok('--stop-after', 'prelude')
        for args in (['--resume', '--stop-after', 'toc'], ['--resume', '--stop-after', 'prelude'], []):
            before = self.ops()
            self.assertEqual(74, self.run_tool(*args).returncode, args)
            self.assertEqual(before, self.ops(), args)
        self.assertIn('stage-fw: ok', self.ok('--resume'))                      # a refusal is not a failure
        before = self.ops()
        for args in ([], ['--resume']):
            self.assertEqual(74, self.run_tool(*args).returncode, args)
        self.assertEqual(before, self.ops())

    def test_bad_geometry_touches_nothing(self):
        for args in ([], ['--resume']):
            self.assertEqual(74, self.run_tool(*args, BAD_GEOMETRY='1').returncode)
        self.assertEqual([], self.trace())

    def test_unusable_log_stops_before_the_driver(self):
        (self.boot / 'target').write_text('')
        for make in (lambda: self.log.mkdir(), lambda: self.log.symlink_to(self.boot / 'target'),
                     lambda: os.mkfifo(self.log), lambda: self.log.symlink_to('/dev/null')):
            make()
            self.assertEqual(73, self.run_tool().returncode)
            self.assertEqual([], self.trace())
            self.log.rmdir() if self.log.is_dir() and not self.log.is_symlink() else self.log.unlink()

    def test_log_that_fills_up_stops_before_the_next_step(self):
        import resource
        import signal
        def limit():
            signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            resource.setrlimit(resource.RLIMIT_FSIZE, (2000, 2000))
        self.log.write_text('x' * 1870 + '\n')
        result = subprocess.run([str(self.base / 'tool'), 'stage-fw', '--fw-dir', str(self.fw), '--log', str(self.log)],
                                capture_output=True, text=True, timeout=60, preexec_fn=limit,
                                env=dict(os.environ, JOURNAL=str(self.boot / 'journal'),
                                         TRACE=str(self.boot / 'trace'), LOGFILE=str(self.log)))
        self.assertEqual(73, result.returncode, result.stderr)
        self.assertEqual(['write'], [op.split()[0] for op in self.ops()])       # the TOC, never the PSP


if __name__ == '__main__':
    unittest.main()
