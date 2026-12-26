# SPDX-License-Identifier: MIT
"""Offline tests for tools/phxaccel-undo.sh. They work on made-up volumes in a temporary folder only.

PHX_RECOVERY=<mounted BaseSystem volume> runs the script with Recovery's own shell and tools and nothing else.
"""
import os
import pathlib
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "tools/phxaccel-undo.sh"
RECOVERY = os.environ.get("PHX_RECOVERY", "").rstrip("/")
KC = "Library/KernelCollections/AuxiliaryKernelExtensions.kc"
KEXT = "Library/Extensions/PhxAccel.kext"
STAGED = "Library/StagedExtensions/Library/Extensions/PhxAccel.kext"
CLEAN = b"\xcf\xfa\xed\xfe" + b"com.highpoint-tech.kext.HighPointRR\0" * 4000
DIRTY = CLEAN + b"com.luuumi.PhxAccel\0" + b"\1" * 5000


@unittest.skipUnless(sys.platform == "darwin", "uses macOS tools")
class UndoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="phx undo "))
        self.addCleanup(shutil.rmtree, self.tmp)
        self.vols = self.tmp / "Volumes"
        self.stick = self.vols / "PHXRESCUE"
        self.stick.mkdir(parents=True)
        shutil.copy(SCRIPT, self.stick)
        self.data = self.make_volume("MacHD")
        self.assertIn("BACKUP OK", self.run_ok("backup"))

    def make_volume(self, name, build="25G83"):
        system = self.vols / name / "System/Library/CoreServices"
        system.mkdir(parents=True)
        (system / "SystemVersion.plist").write_bytes(plistlib.dumps({"ProductBuildVersion": build}))
        data = self.vols / f"{name} - Data"
        (data / KC).parent.mkdir(parents=True)
        (data / KC).write_bytes(CLEAN)
        other = data / "Library/Extensions/HighPointRR.kext/Contents"
        other.mkdir(parents=True)
        (other / "Info.plist").write_text("highpoint")
        return data

    def install(self, staged=False):
        (self.data / KC).write_bytes(DIRTY)
        for path in [KEXT] + ([STAGED] if staged else []):
            (self.data / path / "Contents").mkdir(parents=True)
            (self.data / path / "Contents/Info.plist").write_text("phxaccel")

    def run_sh(self, *args, **env):
        path = ":".join(f"{RECOVERY}/{d}" for d in ("usr/bin", "bin", "usr/sbin", "sbin")) if RECOVERY else \
            "/usr/bin:/bin:/usr/sbin:/sbin"
        full = {"PATH": path, "PHX_TEST": "1", "PHX_ROOT": str(self.tmp / "none"), "PHX_VOLS": str(self.vols)}
        full.update(env)
        return subprocess.run([f"{RECOVERY}/bin/sh", str(self.stick / SCRIPT.name), *args], env=full,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60)

    def run_ok(self, *args, **env):
        r = self.run_sh(*args, **env)
        self.assertEqual(r.returncode, 0, r.stdout)
        return r.stdout

    def run_stopped(self, reason, *args, **env):
        r = self.run_sh(*args, **env)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("STOPPED: ", r.stdout)
        self.assertIn(reason, r.stdout)
        return r.stdout

    def snapshot(self):
        return {str(p.relative_to(self.vols)): (p.read_bytes() if p.is_file() else None, p.lstat().st_mtime_ns)
                for p in sorted(self.vols.rglob("*"))}

    def assert_clean(self):
        self.assertEqual((self.data / KC).read_bytes(), CLEAN)
        self.assertEqual((self.data / KC).stat().st_mode & 0o7777, 0o744)
        self.assertEqual([p.name for p in (self.data / "Library/Extensions").iterdir()], ["HighPointRR.kext"])
        self.assertFalse((self.data / STAGED).exists())
        self.assertEqual([p.name for p in (self.data / KC).parent.iterdir()], [pathlib.Path(KC).name])

    def test_undo_restores_and_keeps_what_it_removed(self):
        self.install(staged=True)
        self.assertIn("UNDO OK", self.run_ok("undo"))
        self.assert_clean()
        aside = self.data / "Library/PhxAccel-set-aside-1"
        self.assertEqual((aside / "AuxiliaryKernelExtensions.kc").read_bytes(), DIRTY)
        self.assertEqual((aside / "PhxAccel.kext/Contents/Info.plist").read_text(), "phxaccel")
        self.assertTrue((aside / "PhxAccel-staged.kext").is_dir())

    def test_second_undo_changes_nothing(self):
        self.install()
        self.run_ok("undo")
        before = self.snapshot()
        self.assertIn("NOTHING TO DO", self.run_ok("undo"))
        self.assertEqual(self.snapshot(), before)
        out = self.run_ok("check")
        self.assertIn("writable: yes", out)
        self.assertIn("NOTHING TO DO", out)

    def test_undo_twice_after_reinstall_uses_a_new_folder(self):
        for n in (1, 2):
            self.install()
            self.run_ok("undo")
            self.assertTrue((self.data / f"Library/PhxAccel-set-aside-{n}/PhxAccel.kext").is_dir())
        self.assert_clean()

    def test_check_changes_nothing(self):
        self.install(staged=True)
        before = self.snapshot()
        out = self.run_ok("check")
        self.assertIn("CHECK ONLY", out)
        self.assertIn("contains PhxAccel", out)
        self.assertEqual(self.snapshot(), before)

    def test_finishes_after_power_loss(self):
        self.install()                                         # lost before the swap: temporary file left behind
        (self.data / (KC + ".phx-new")).write_bytes(CLEAN[:100])
        self.run_ok("undo")
        self.assert_clean()
        (self.data / KEXT).mkdir()                             # lost after the swap: only the kext is left
        self.run_ok("undo")
        self.assert_clean()

    def test_missing_collection_is_restored(self):
        self.install()
        (self.data / KC).unlink()
        self.run_ok("undo")
        self.assert_clean()

    def test_bad_backups_change_nothing(self):
        self.install()
        backup = self.stick / "backup"
        good = {p.name: p.read_bytes() for p in backup.iterdir()}
        cases = [("collection.kc", CLEAN[:-1], "damaged"), ("collection.kc", b"", "missing"),
                 ("collection.sha256", b"0\n", "damaged"), ("build.txt", b"25A1\n", "Use: undo --no-backup")]
        for name, content, reason in cases:
            with self.subTest(name=name, reason=reason):
                (backup / name).write_bytes(content)
                before = self.snapshot()
                self.run_stopped(reason, "undo")
                self.assertEqual(self.snapshot(), before)
                (backup / name).write_bytes(good[name])
        self.run_ok("undo")

    def test_no_backup_moves_both_aside(self):
        self.install()
        shutil.rmtree(self.stick / "backup")
        self.run_stopped("missing", "undo")
        self.run_ok("undo", "--no-backup")
        self.assertFalse((self.data / KC).exists())
        self.assertFalse((self.data / KEXT).exists())
        aside = self.data / "Library/PhxAccel-set-aside-1"
        self.assertEqual((aside / "AuxiliaryKernelExtensions.kc").read_bytes(), DIRTY)
        self.assertTrue((self.data / "Library/Extensions/HighPointRR.kext").is_dir())

    def test_backup_refuses_a_mac_that_has_the_driver(self):
        shutil.rmtree(self.stick / "backup")
        self.install()
        self.run_stopped("already installed", "backup")
        shutil.rmtree(self.data / KEXT)
        self.run_stopped("already contains", "backup")
        self.assertFalse((self.stick / "backup").exists())

    def test_backup_never_overwrites(self):
        self.run_stopped("already exists", "backup")

    def test_two_systems_need_a_choice(self):
        self.install()
        other = self.make_volume("Clone")
        before = self.snapshot()
        self.run_stopped("more than one macOS", "undo")
        self.assertEqual(self.snapshot(), before)
        self.run_ok("undo", "--volume", str(self.data))
        self.assert_clean()
        self.assertFalse((other / "Library/PhxAccel-set-aside-1").exists())

    def test_no_system_mounted(self):
        shutil.rmtree(self.data)
        self.run_stopped("Disk Utility", "check")

    def test_running_macos_uses_its_own_root(self):
        self.install()
        self.make_volume("Clone")
        root = self.tmp / "root"
        shutil.copytree(self.data, root)
        shutil.copytree(self.vols / "MacHD/System", root / "System")
        self.data = root
        self.run_ok("undo", PHX_ROOT=str(root))
        self.assert_clean()

    def test_read_only_volume(self):
        self.install()
        folder = (self.data / KC).parent
        folder.chmod(0o555)
        self.addCleanup(folder.chmod, 0o755)
        if os.geteuid():
            self.run_stopped("read-only", "undo")
            self.assertIn("writable: no", self.run_ok("check"))

    @unittest.skipUnless(os.geteuid(), "root is allowed to")
    def test_needs_sudo_outside_tests(self):
        self.install()
        self.run_stopped("sudo", "undo", "--volume", str(self.data), PHX_TEST="0")

    def test_full_disk_leaves_the_old_collection(self):
        image, mount = self.tmp / "small.dmg", self.vols / "Small - Data"
        subprocess.run(["hdiutil", "create", "-quiet", "-size", "4m", "-fs", "HFS+", "-volname", "small", str(image)], check=True)
        mount.mkdir()
        subprocess.run(["hdiutil", "attach", "-quiet", "-nobrowse", "-mountpoint", str(mount), str(image)], check=True)
        self.addCleanup(subprocess.run, ["hdiutil", "detach", "-quiet", "-force", str(mount)], check=True)
        self.install()
        shutil.copytree(self.data / "Library", mount / "Library")
        try:
            with open(mount / "fill", "wb", buffering=0) as f:
                while True:
                    f.write(b"\0" * 4096)
        except OSError:
            pass
        r = self.run_sh("undo", "--volume", str(mount))
        self.assertNotEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("UNDO OK", r.stdout)
        self.assertEqual((mount / KC).read_bytes(), DIRTY)
        self.assertTrue((mount / KEXT).is_dir())
        (mount / "fill").unlink()
        self.run_ok("undo", "--volume", str(mount))
        self.assertEqual((mount / KC).read_bytes(), CLEAN)


if __name__ == "__main__":
    unittest.main()
