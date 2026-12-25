# SPDX-License-Identifier: MIT
"""Tested-checkpoint identity/refusal tests; never open a GPU client.

SOURCE_SHA names the source that ran on hardware, so it must not follow the current driver.
"""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools.upstream34_layout import submit_memsync as m

sys.path.insert(0, str(m.ROOT / 'tools'))
import build34_ring_backpressure as ring
import build34_wait_deadline as wait


class Tests(unittest.TestCase):
    def test_checkpoint_matches_exact_hardware_tested_source(self):
        tested = m.read_checkpoint(m.DRIVER)
        self.assertEqual(m.sha(tested), m.SOURCE_SHA)
        self.assertEqual(tested, m.reviewed_inputs()[m.DRIVER])
        self.assertEqual(m.sha(m.extract(tested).encode()), m.FUNCTION_SHA)

    def test_current_driver_adds_only_the_two_reviewed_wait_fixes(self):
        tested, current = m.read_checkpoint(m.DRIVER), (m.ROOT / m.DRIVER).read_bytes()
        self.assertEqual(m.sha(current), ring.CANDIDATE_SHA)
        before, after = ring.submit_method(tested), ring.submit_method(current)
        undone = current.replace(after, before).replace(wait.method(current), wait.method(tested))
        self.assertEqual(undone, tested)
        # Everything gpuSubmit writes to the ring, the ACQUIRE prefix included, is byte-identical.
        boundary = b'    const uint32_t vmid = vmBind(handle);\n'
        self.assertEqual((before.count(boundary), after.count(boundary)), (1, 1))
        self.assertEqual(after.split(boundary)[1], before.split(boundary)[1])
        self.assertIn(b'0x0000c3b1u', after.split(boundary)[1])
        need = b'const uint32_t need = n * 4 + 8 + (q.gfx ? 0u : 8u);\n'
        self.assertEqual((before.count(need), after.count(need)), (1, 1))

    def test_only_two_original_function_sites_change(self):
        original = m.mec_range.read_base(m.DRIVER)
        before = m.outer_memsync.ring_padding.extract(original.decode())
        tested = m.read_checkpoint(m.DRIVER)
        after = m.extract(tested)
        self.assertEqual(after, m.outer_memsync.transform(before, 'acquire-prefix'))
        self.assertEqual(tested.decode().replace(after, before).encode(), original)

    def test_original34_admission_still_refuses_modified_source(self):
        with self.assertRaisesRegex(ValueError, 'Current source differs from original build34'):
            m.mec_range.verify_current_inputs(m.mec_range.protected_base_inputs(), m.ROOT)
        with self.assertRaises(ValueError):
            m.outer_memsync.candidate_source((m.ROOT / m.DRIVER).read_bytes(), 'acquire-prefix')

    def test_source_or_function_drift_refused(self):
        tested = m.read_checkpoint(m.DRIVER)
        self.assertIn(b'0x0000c3b1u', tested)
        for data in (tested + b'\n', tested.replace(b'0x0000c3b1u', b'0x00000000u'),
                     m.mec_range.read_base(m.DRIVER), (m.ROOT / m.DRIVER).read_bytes()):
            with self.assertRaises(ValueError):
                m.extract(data)

    def test_other_input_missing_drift_and_symlink_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            expected = {'driver': b'accepted', 'helper': b'preserved'}
            for name, value in expected.items():
                (root / name).write_bytes(value)
            self.assertEqual(set(m.verify_inputs(expected, root)), set(expected))
            for name in expected:
                path = root / name
                path.write_bytes(b'drift')
                with self.assertRaises(ValueError):
                    m.verify_inputs(expected, root)
                path.unlink()
                with self.assertRaises(ValueError):
                    m.verify_inputs(expected, root)
                backing = root / (name + '-backing')
                backing.write_bytes(expected[name]);path.symlink_to(backing)
                with self.assertRaises(ValueError):
                    m.verify_inputs(expected, root)
                path.unlink();path.write_bytes(expected[name])

    def test_destination_and_platform_refused_before_output(self):
        with patch.object(m.platform, 'machine', return_value='arm64'):
            with self.assertRaises(RuntimeError):
                m.exercise(m.ROOT / 'build/never-created-integrated-submit-private')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            existing = root / 'build/existing'
            existing.mkdir(parents=True)
            with patch.object(m, 'ROOT', root), \
                    patch.object(m.platform, 'machine', return_value='x86_64'), \
                    patch.object(m.shutil, 'which', return_value='clang++'):
                for destination in (existing, root / 'outside'):
                    with self.assertRaises(ValueError):
                        m.exercise(destination)


if __name__ == '__main__':
    unittest.main()
