# SPDX-License-Identifier: MIT
"""Offline tests for tools/phxmetal-files.sh. They work on made-up volumes in a temporary folder only.

PHX_RECOVERY=<mounted BaseSystem volume> runs "check" and "remove" with Recovery's own shell and tools and nothing else.
"""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "tools/phxmetal-files.sh"
RECOVERY = os.environ.get("PHX_RECOVERY", "").rstrip("/")
SYSTEM_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"
GPU = "Library/GPUBundles"


@unittest.skipUnless(sys.platform == "darwin", "uses macOS tools")
class MetalFilesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="phx metal "))
        self.addCleanup(self.cleanup)
        self.vols = self.tmp / "Volumes"
        self.stick = self.vols / "PHXRESCUE"
        self.stick.mkdir(parents=True)
        shutil.copy(SCRIPT, self.stick)
        self.data = self.make_volume("MacHD")
        self.home = self.data / GPU
        self.stubs = self.tmp / "stubs"
        self.stubs.mkdir()
        self.stub("ioreg", "exit 0")
        self.stage = self.tmp / "stage"
        self.make_stage()
        self.id = self.run_macos("id", "--stage", str(self.stage)).stdout.strip()
        self.assertRegex(self.id, r"^[0-9a-f]{64}$")

    def cleanup(self):
        subprocess.run(["chmod", "-R", "u+rwX", str(self.tmp)], check=False)
        shutil.rmtree(self.tmp)

    def make_volume(self, name):
        data = self.vols / f"{name} - Data"
        for d in ("Library/Extensions", "Library/KernelCollections", GPU):
            (data / d).mkdir(parents=True)
        return data

    def make_stage(self):
        macos = self.stage / "NVMTLDriver.bundle/Contents/MacOS"
        (macos / "air-runtime").mkdir(parents=True)
        shutil.copyfile("/usr/bin/true", macos / "NVMTLDriver")
        shutil.copyfile("/usr/bin/false", macos / "air-runtime/libLLVM.dylib")
        (macos.parent / "Info.plist").write_text(
            '<?xml version="1.0"?><plist version="1.0"><dict><key>CFBundleExecutable</key><string>NVMTLDriver</string>'
            '<key>CFBundleIdentifier</key><string>test.NVMTLDriver</string></dict></plist>')
        for target in (macos / "air-runtime/libLLVM.dylib", self.stage / "NVMTLDriver.bundle"):
            subprocess.run(["codesign", "--force", "--sign", "-", str(target)], check=True, capture_output=True)
        nvmtl = self.stage / "nvmtl"
        nvmtl.mkdir()
        (nvmtl / "libvulkan.1.4.362.dylib").write_bytes(b"loader" * 1000)
        (nvmtl / "libvulkan.dylib").symlink_to("libvulkan.1.4.362.dylib")
        (nvmtl / "nvrm610.conf").write_text("NVMTL_COMPUTE_WAVE_SIZE=32\n")
        (nvmtl / "nvrm610.conf").chmod(0o666)

    def stub(self, name, body):
        (self.stubs / name).write_text(f"#!/bin/sh\n{body}\n")
        (self.stubs / name).chmod(0o755)

    def run_sh(self, shell, path, root, *args):
        env = {"PATH": path, "PHX_TEST": "1", "PHX_ROOT": str(root), "PHX_VOLS": str(self.vols)}
        return subprocess.run([shell, str(self.stick / SCRIPT.name), *args], env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, timeout=60)

    def run_macos(self, *args):
        return self.run_sh("/bin/sh", f"{self.stubs}:{SYSTEM_PATH}", self.data, *args)

    def run_rescue(self, *args):
        """As in Recovery: the volume has to be found, and only Recovery's tools exist if PHX_RECOVERY is set."""
        path = ":".join(f"{RECOVERY}/{d}" for d in ("usr/bin", "bin", "usr/sbin", "sbin")) if RECOVERY else SYSTEM_PATH
        return self.run_sh(f"{RECOVERY}/bin/sh", path, self.tmp / "none", *args)

    def install(self, want=None):
        return self.run_macos("install", "--stage", str(self.stage), "--id", want or self.id)

    def ok(self, result, *texts):
        self.assertEqual(result.returncode, 0, result.stdout)
        for text in texts:
            self.assertIn(text, result.stdout)

    def stopped(self, result, reason):
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("STOPPED: ", result.stdout)
        self.assertIn(reason, result.stdout)

    def snapshot(self):
        return {str(p.relative_to(self.data)): (p.is_symlink(), p.read_bytes() if p.is_file() else None,
                                                p.lstat().st_mode, p.lstat().st_mtime_ns)
                for p in sorted(self.data.rglob("*"))}

    def assert_empty(self):
        self.assertEqual(sorted(p.name for p in self.home.iterdir()), [])

    def test_install_check_remove(self):
        self.ok(self.install(), "INSTALL OK")
        self.assertEqual(sorted(p.name for p in self.home.iterdir()), ["NVMTLDriver.bundle", "nvmtl"])
        self.assertEqual(os.readlink(self.home / "nvmtl/libvulkan.dylib"), "libvulkan.1.4.362.dylib")
        for p in self.home.rglob("*"):
            if not p.is_symlink():
                self.assertEqual(p.stat().st_mode & 0o022, 0, p)
                self.assertEqual(p.stat().st_mode & 0o004, 0o004, p)
        before = self.snapshot()
        self.ok(self.run_rescue("check"), "files: good", self.id, "writable: yes", "CHECK ONLY")
        self.assertEqual(self.snapshot(), before)
        self.ok(self.run_rescue("remove"), "REMOVE OK")
        self.assert_empty()
        aside = self.data / "Library/PhxMetal-set-aside-1"
        self.assertEqual((aside / "nvmtl/nvrm610.conf").read_text(), "NVMTL_COMPUTE_WAVE_SIZE=32\n")
        self.assertTrue((aside / "NVMTLDriver.bundle/Contents/MacOS/NVMTLDriver").is_file())

    def test_nothing_installed(self):
        before = self.snapshot()
        self.ok(self.run_rescue("check"), "NOTHING INSTALLED")
        self.ok(self.run_rescue("remove"), "NOTHING TO DO")
        self.assertEqual(self.snapshot(), before)

    def test_missing_folder_counts_as_nothing_installed(self):
        self.home.rmdir()
        self.ok(self.run_rescue("remove"), "NOTHING TO DO")
        self.stopped(self.install(), "does not exist")

    def test_reinstall_uses_a_new_aside_folder(self):
        for n in (1, 2):
            self.ok(self.install())
            self.ok(self.run_rescue("remove"))
            self.assertTrue((self.data / f"Library/PhxMetal-set-aside-{n}/nvmtl").is_dir())
        self.assert_empty()

    def test_other_files_stay(self):
        (self.home / "Other.bundle").mkdir()
        self.ok(self.install())
        self.ok(self.run_rescue("remove"))
        self.assertEqual([p.name for p in self.home.iterdir()], ["Other.bundle"])

    def test_wrong_id_and_changed_stage(self):
        self.stopped(self.install("0" * 64), "not the expected set of files")
        (self.stage / "nvmtl/nvrm610.conf").write_text("NVMTL_ALLOW_NN=1\n")
        self.stopped(self.install(), "not the expected set of files")
        self.assert_empty()

    def test_id_covers_names_links_and_extra_files(self):
        def current():
            return self.run_macos("id", "--stage", str(self.stage)).stdout.strip()
        link = self.stage / "nvmtl/libvulkan.dylib"
        link.unlink()
        self.assertNotEqual(current(), self.id)
        link.symlink_to("/tmp/other.dylib")
        self.assertNotEqual(current(), self.id)
        link.unlink()
        link.symlink_to("libvulkan.1.4.362.dylib")
        self.assertEqual(current(), self.id)
        (self.stage / "nvmtl/extra").write_text("x")
        self.assertNotEqual(current(), self.id)

    def test_odd_file_name_is_refused(self):
        (self.stage / "nvmtl/a b").write_text("x")
        self.stopped(self.run_macos("id", "--stage", str(self.stage)), "unexpected file name")

    def test_damaged_signature(self):
        with (self.stage / "NVMTLDriver.bundle/Contents/MacOS/NVMTLDriver").open("r+b") as f:
            f.seek(0x1100)
            f.write(b"damage")
        self.stopped(self.install(self.run_macos("id", "--stage", str(self.stage)).stdout.strip()), "signature")
        self.assert_empty()

    def test_second_install_changes_nothing(self):
        self.ok(self.install())
        before = self.snapshot()
        self.stopped(self.install(), "already there")
        self.assertEqual(self.snapshot(), before)

    def test_allow_list_blocks_install_and_is_reported(self):
        for path in (f"{GPU}/nvmtl-allow.txt", "Library/Extensions/nvmtl-allow.txt"):
            (self.data / path).write_text("*\n")
            self.stopped(self.install(), "remove that list first")
            self.ok(self.run_rescue("check"), "NOTE: apps may get Metal")
            (self.data / path).unlink()

    def test_install_refused_while_the_gpu_is_claimed(self):
        self.stub("ioreg", 'echo "+-o NMXAccel  <class NMXAccel>"')
        self.stopped(self.install(), "the GPU is claimed")
        self.assert_empty()

    def test_install_refused_in_recovery(self):
        r = self.run_sh("/bin/sh", SYSTEM_PATH, self.tmp / "none", "install", "--stage", str(self.stage), "--id", self.id)
        self.stopped(r, "only in macOS")

    def test_failed_copy_leaves_nothing(self):
        self.stub("cp", 'case $2 in */nvmtl) /bin/cp "$@"; exit 1 ;; esac; exec /bin/cp "$@"')
        self.assertEqual(self.install().returncode, 1)
        self.assert_empty()

    def test_bad_copy_leaves_nothing(self):
        self.stub("cp", '/bin/cp "$@"; [ -f "$3/nvrm610.conf" ] && echo bad >> "$3/nvrm610.conf"; exit 0')
        self.stopped(self.install(), "the copy does not match")
        self.assert_empty()

    def test_failed_last_move_leaves_nothing(self):
        self.stub("mv", 'case $1 in */.phx-new/NVMTLDriver.bundle) exit 1 ;; esac; exec /bin/mv "$@"')
        self.stopped(self.install(), "could not put the plugin in place")
        self.assert_empty()

    def test_power_loss_during_install(self):
        for have in ((".phx-new",), (".phx-new", "nvmtl")):
            self.ok(self.install())
            (self.home / ".phx-new").mkdir()
            shutil.move(self.home / "NVMTLDriver.bundle", self.home / ".phx-new")
            if "nvmtl" not in have:
                shutil.move(self.home / "nvmtl", self.home / ".phx-new")
            self.ok(self.run_rescue("check"), "files: incomplete")
            self.stopped(self.install(), "already there")
            self.ok(self.run_rescue("remove"), "REMOVE OK")
            self.assert_empty()

    def test_power_loss_during_remove(self):
        self.ok(self.install())
        shutil.move(self.home / "NVMTLDriver.bundle", self.data / "Library/aside")
        self.ok(self.run_rescue("remove"), "REMOVE OK")
        self.assert_empty()

    def test_files_from_elsewhere_are_left_alone(self):
        shutil.copytree(self.stage / "nvmtl", self.home / "nvmtl", symlinks=True)
        before = self.snapshot()
        self.ok(self.run_rescue("check"), "installed by this script: no")
        self.stopped(self.run_rescue("remove"), "leaves them alone")
        self.assertEqual(self.snapshot(), before)

    def test_changed_files_are_reported_and_still_removable(self):
        self.ok(self.install())
        conf = self.home / "nvmtl/nvrm610.conf"
        original = conf.read_text()
        conf.write_text("changed")
        self.ok(self.run_rescue("check"), "changed since the install")
        conf.write_text(original)
        conf.chmod(0o666)
        self.ok(self.run_rescue("check"), "writable by others")
        self.ok(self.run_rescue("remove"), "REMOVE OK")
        self.assert_empty()

    def test_linked_folder_is_refused(self):
        self.home.rmdir()
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        self.home.symlink_to(elsewhere)
        self.stopped(self.install(), "is a link")
        self.stopped(self.run_rescue("remove"), "is a link")

    def test_read_only_volume(self):
        self.ok(self.install())
        self.home.chmod(0o555)
        self.stopped(self.run_rescue("remove"), "read-only")
        self.home.chmod(0o755)
        self.ok(self.run_rescue("remove"))

    def test_two_systems(self):
        self.ok(self.install())
        other = self.make_volume("Second")
        self.stopped(self.run_rescue("remove"), "more than one macOS")
        self.ok(self.run_rescue("remove", "--volume", str(self.data)))
        self.assert_empty()
        self.assertEqual(sorted(p.name for p in (other / "Library").iterdir()),
                         ["Extensions", "GPUBundles", "KernelCollections"])

    def test_no_system(self):
        shutil.rmtree(self.data)
        self.stopped(self.run_rescue("check"), "no macOS was found")

    def test_bad_usage(self):
        self.assertEqual(self.run_macos().returncode, 2)
        self.stopped(self.run_macos("wipe"), "unknown command")
        self.stopped(self.run_macos("check", "--force"), "needs a value")
        self.stopped(self.run_macos("install", "--stage", str(self.stage)), "--id is needed")
        self.stopped(self.run_macos("install", "--id", self.id), "--stage is needed")


if __name__ == "__main__":
    unittest.main()
