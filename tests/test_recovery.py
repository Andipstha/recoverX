"""Unit tests for PhotoRec command generation, validation, progress parsing, resume, and file counting."""

import os
import shutil
import tempfile
import unittest

from recoverx import recovery


class TestRecoveryLogic(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="rx-test-rec-")
        self.img = os.path.join(self.tmpdir, "card.img")
        with open(self.img, "wb") as fh:
            fh.truncate(1024 * 1024)

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_check_recovery_destination_blocks_devices(self):
        out = os.path.join(self.tmpdir, "out")
        os.makedirs(out)
        self.assertIn("free", recovery.check_recovery_destination(self.img, out))

        with self.assertRaises(recovery.RecoveryError):
            recovery.check_recovery_destination("/dev/rdisk4", out)
        with self.assertRaises(recovery.RecoveryError):
            recovery.check_recovery_destination(r"\\.\PhysicalDrive1", out)
        with self.assertRaises(recovery.RecoveryError):
            recovery.check_recovery_destination(self.img, r"\\.\PhysicalDrive1")
        with self.assertRaises(recovery.RecoveryError):
            recovery.check_recovery_destination(os.path.join(self.tmpdir, "missing.img"), out)

    def test_build_photorec_command(self):
        cmd_all = recovery.build_photorec_command(recovery.RecoveryConfig(
            image_path=self.img, output_root=self.tmpdir, formats=None,
        ))
        self.assertEqual(
            cmd_all,
            "partition_none,fileopt,everything,enable,options,paranoid,keep_corrupted_file_no,search",
        )

        cmd_custom = recovery.build_photorec_command(recovery.RecoveryConfig(
            image_path=self.img,
            output_root=self.tmpdir,
            formats=frozenset({"jpg", "tif"}),
            partition=1,
            paranoid=False,
            keep_corrupted=True,
        ))
        self.assertEqual(
            cmd_custom,
            "fileopt,everything,disable,jpg,enable,tif,enable,options,paranoid_no,keep_corrupted_file,1,wholespace,search",
        )

        with self.assertRaises(ValueError):
            recovery.build_photorec_command(recovery.RecoveryConfig(
                image_path=self.img, output_root=self.tmpdir, formats=frozenset(),
            ))

    def test_parse_and_prepare_session_for_resume(self):
        ses = os.path.join(self.tmpdir, "photorec.ses")
        with open(ses, "wb") as fh:
            fh.write(
                (
                    f"#1797453807\n{self.img} partition_none,options,paranoid,search,status=ext2_off,inter\n"
                    "1000-1999\n2500-2999\n"
                ).encode("utf-8") + b"\x00" * 32
            )

        parsed = recovery.parse_session_file(ses)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["image_path"], self.img)
        self.assertEqual(parsed["remaining_sectors"], 1500)

        new_img = os.path.join(self.tmpdir, "alias.img")
        recovery._prepare_session_for_resume(ses, new_img)
        with open(ses, "rb") as fh:
            raw = fh.read()
        self.assertNotIn(b"\x00", raw)
        text = raw.decode("utf-8")
        self.assertNotIn(",inter", text)
        self.assertIn(new_img, text)

    def test_extract_progress_fields_and_count_recovered_files(self):
        sample = (
            "\x1b[2JPass 1 - Reading sector 45000/120000, 12/150000 files\n"
            "Estimated time to completion 01h02m05\n"
            "184 files found\n"
        )
        fields = recovery._extract_progress_fields(sample)
        self.assertEqual(fields["pass_num"], 1)
        self.assertEqual(fields["sector_done"], 45000)
        self.assertEqual(fields["sector_total"], 120000)
        self.assertEqual(fields["eta_seconds"], 3725)
        self.assertEqual(fields["files_found"], 184)

        job_dir = os.path.join(self.tmpdir, "job_20261217-120000")
        r1 = os.path.join(job_dir, "recup_dir.1")
        os.makedirs(r1)
        for name in ("f001.jpg", "f002.arw", "f003.ARW", "report.xml"):
            open(os.path.join(r1, name), "wb").close()
        total, by_ext = recovery.count_recovered_files(job_dir)
        self.assertEqual(total, 3)
        self.assertEqual(by_ext, {"jpg": 1, "arw": 2})


if __name__ == "__main__":
    unittest.main()
