# SPDX-License-Identifier: MIT
"""Offline tests for tools/phxaccel-install.sh on a made-up volume, with stand-ins for Apple's linker, SIP and NVRAM."""
import hashlib
import pathlib
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest

TOOLS = pathlib.Path(__file__).resolve().parents[1] / "tools"
KC = "Library/KernelCollections/AuxiliaryKernelExtensions.kc"
OLD = ["com.apple.driver.AppleMobileDevice\t4.0\t/Library/Apple/AppleMobileDevice.kext\t",
       "com.highpoint-tech.kext.HighPointRR\t4.22.1\t/Library/Extensions/HighPointRR.kext\t"]
# A made-up collection is the text that "kmutil inspect" prints. FAKE selects how linking goes wrong.
KMUTIL = r'''#!/bin/bash
mode=$1; shift
if [ "$mode" = inspect ]; then [ "$FAKE" != unreadable ] || case "${@: -1}" in *phx-new) exit 1;; esac; cat "${@: -1}"; exit; fi
paths=()
while [ $# -gt 0 ]; do case $1 in -A) out=$2; shift 2;; -p) paths+=("$2"); shift 2;; *) shift;; esac; done
case $FAKE in fail) exit 1;; nothing) exit 0;; term) kill -TERM $PPID; sleep 0.2;; esac
{ echo "Extension Information:"
  for p in "${paths[@]}"; do case $p in
    */PhxAccel.kext) [ "$FAKE" = drops-driver ] || printf 'com.luuumi.PhxAccel\t0.3\t%s\t\n' "$p";;
    */AppleMobileDevice.kext) [ "$FAKE" = drops-other ] || printf 'com.apple.driver.AppleMobileDevice\t4.0\t%s\t\n' "$p";;
    */HighPointRR.kext) printf 'com.highpoint-tech.kext.HighPointRR\t4.22.1\t%s\t\n' "$p";;
  esac; done
  [ "$FAKE" != adds ] || printf 'com.example.extra\t1\t/x.kext\t\n'; } > "$out"
exit 0
'''


@unittest.skipUnless(sys.platform == "darwin", "uses macOS tools")
class InstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="phx install "))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.root = self.tmp / "root"
        core = self.root / "System/Library/CoreServices"
        core.mkdir(parents=True)
        (core / "SystemVersion.plist").write_bytes(plistlib.dumps({"ProductBuildVersion": "25G83"}))
        (self.root / KC).parent.mkdir(parents=True)
        (self.root / KC).write_text("Extension Information:\n" + "\n".join(OLD) + "\n")
        (self.root / "Library/Extensions/HighPointRR.kext").mkdir(parents=True)
        self.tools = self.tmp / "tools"
        self.tools.mkdir()
        for name in ("phxaccel-install.sh", "phxaccel-undo.sh"):
            shutil.copy(TOOLS / name, self.tools)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.stub("kmutil", KMUTIL)
        self.stub("csrutil", '#!/bin/sh\necho "System Integrity Protection status: ${SIP:-disabled}."\n')
        self.stub("nvram", '#!/bin/sh\n[ "$ARMED" = 1 ]\n')
        self.stub("otool", '#!/bin/sh\n[ "$FAKE" = codeless ] || sed -n "s/^\\(com[^\t]*\\).*/  entry_id \\1 (offset 32)/p" "$2"\n')
        self.driver = self.tmp / "PhxAccel.kext"
        (self.driver / "Contents/MacOS").mkdir(parents=True)
        (self.driver / "Contents/Info.plist").write_bytes(plistlib.dumps(
            {"CFBundleIdentifier": "com.luuumi.PhxAccel", "CFBundleVersion": "0.3", "CFBundleExecutable": "PhxAccel"}))
        shutil.copy("/usr/bin/true", self.driver / "Contents/MacOS/PhxAccel")
        subprocess.run(["codesign", "--force", "--sign", "-", str(self.driver)], check=True, stderr=subprocess.DEVNULL)
        self.sha = hashlib.sha256((self.driver / "Contents/MacOS/PhxAccel").read_bytes()).hexdigest()
        self.backup = self.tmp / "backup"
        subprocess.run(["sh", str(self.tools / "phxaccel-undo.sh"), "backup", "--backup", str(self.backup)],
                       env=self.env(), check=True, stdout=subprocess.DEVNULL)
        self.clean = self.snapshot()

    def stub(self, name, text):
        (self.bin / name).write_text(text)
        (self.bin / name).chmod(0o755)

    def env(self, **extra):
        return {"PATH": f"{self.bin}:/usr/bin:/bin:/usr/sbin:/sbin", "PHX_TEST": "1", "PHX_ROOT": str(self.root),
                "PHX_VOLS": str(self.tmp / "none"), **extra}

    def run_sh(self, mode, sha=None, **extra):
        return subprocess.run(["sh", str(self.tools / "phxaccel-install.sh"), mode, "--driver", str(self.driver), "--sha256",
                               sha or self.sha, "--backup", str(self.backup)], env=self.env(**extra), text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)

    def snapshot(self):
        """Everything under Library except what an undo set aside."""
        lib = self.root / "Library"
        return {str(p.relative_to(lib)): p.read_bytes() if p.is_file() else None for p in sorted(lib.rglob("*"))
                if not p.relative_to(lib).parts[0].startswith("PhxAccel-set-aside-")}

    def refused(self, reason, r):
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertIn(reason, r.stdout)
        self.assertNotIn("INSTALL OK", r.stdout)
        self.assertEqual(self.snapshot(), self.clean, r.stdout)

    def test_check_changes_nothing(self):
        r = self.run_sh("check")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("CHECK OK", r.stdout)
        self.assertEqual(self.snapshot(), self.clean)

    def test_install_then_undo(self):
        r = self.run_sh("install")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("INSTALL OK", r.stdout)
        text = (self.root / KC).read_text()
        for line in OLD + [f"com.luuumi.PhxAccel\t0.3\t{self.root}/Library/Extensions/PhxAccel.kext"]:
            self.assertIn(line, text)
        self.assertEqual([p.name for p in (self.root / KC).parent.iterdir()], [pathlib.Path(KC).name])
        self.assertTrue((self.root / "Library/Extensions/PhxAccel.kext/Contents/MacOS/PhxAccel").is_file())
        again = self.run_sh("install")
        self.assertIn("no longer matches the undo backup", again.stdout)
        self.assertEqual((self.root / KC).read_text(), text)
        subprocess.run(["sh", str(self.tools / "phxaccel-undo.sh"), "undo", "--backup", str(self.backup)],
                       env=self.env(), check=True, stdout=subprocess.DEVNULL)
        self.assertEqual(self.snapshot(), self.clean)

    def test_refuses_before_changing_anything(self):
        self.refused("not the expected build", self.run_sh("install", sha="0" * 64))
        self.refused("phxfb-boot is set", self.run_sh("install", ARMED="1"))
        self.refused("System Integrity Protection", self.run_sh("install", SIP="enabled"))
        (self.backup / "collection.kc").write_text("damaged")
        self.refused("undo check failed", self.run_sh("install"))

    def test_refuses_when_the_mac_changed_after_the_backup(self):
        with open(self.root / KC, "a") as f:
            f.write("com.example.new\t1\t/new.kext\t\n")
        self.clean = self.snapshot()
        self.refused("no longer matches", self.run_sh("install"))

    def test_failed_link_is_taken_back_out(self):
        for fake, reason in [("fail", "linker failed"), ("nothing", "made nothing"), ("drops-driver", "expected drivers"),
                             ("drops-other", "expected drivers"), ("adds", "expected drivers"),
                             ("unreadable", "cannot read the new"), ("codeless", "code is missing"), ("term", "NOT INSTALLED")]:
            with self.subTest(fake=fake):
                r = self.run_sh("install", FAKE=fake)
                self.refused(reason, r)
                self.assertIn("NOT INSTALLED", r.stdout)

    def test_failure_after_the_swap_is_undone(self):
        # The second "sync" is the one after the swap; damage the live file there.
        self.stub("sync", f'#!/bin/sh\necho x >> "{self.tmp}/n"\n[ "$(wc -l < "{self.tmp}/n")" -ne 2 ] || echo bad >> "{self.root}/{KC}"\n')
        r = self.run_sh("install")
        self.refused("on disk does not match", r)
        self.assertIn("UNDO OK", r.stdout)



if __name__ == "__main__":
    unittest.main()
