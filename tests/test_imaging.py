"""Unit tests for destination validation, source regexes, helper CLI, SHA-256, bad-sector zero-fill, and cancel."""

import hashlib
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from recoverx import imaging, imaging_helper
from recoverx.platform.types import Disk


class TestDestinationChecks(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="rx-test-img-")
        self.disk = Disk(
            id="disk4",
            name="SDXC Reader",
            size=8 * 1024 ** 3,
            protocol="Secure Digital",
            readonly=False,
            block_size=512,
            device="/dev/disk4",
            raw="/dev/rdisk4",
        )
        imaging.clear_volume_cache()

    def tearDown(self):
        imaging.clear_volume_cache()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _run_check(self, filename, whole_disks=None, filesystem="apfs", free=32 * 1024 ** 3):
        vol = {
            "mount_point": self.tmpdir,
            "filesystem": filesystem,
            "filesystem_name": filesystem.upper(),
            "whole_disks": whole_disks if whole_disks is not None else {"disk0"},
        }
        usage = shutil._ntuple_diskusage(free * 2, free, free)
        with mock.patch("recoverx.imaging.volume_info_for_path", return_value=vol), \
             mock.patch("recoverx.imaging.shutil.disk_usage", return_value=usage):
            return imaging.check_destination(self.disk, self.tmpdir, filename)

    def test_valid_destination_passes(self):
        summary = self._run_check("card.img")
        self.assertIn("APFS", summary)

    def test_rejects_same_disk(self):
        with self.assertRaises(imaging.DestinationError):
            self._run_check("card.img", whole_disks={"disk4"})

    def test_rejects_fat32_over_4gb_and_allows_under_4gb(self):
        with self.assertRaises(imaging.DestinationError):
            self._run_check("card.img", filesystem="fat32")
        small = Disk(
            id="disk4", name="Small Card", size=2 * 1024 ** 3,
            protocol="SD", readonly=False, block_size=512, device="/dev/disk4", raw="/dev/rdisk4",
        )
        vol = {"mount_point": self.tmpdir, "filesystem": "fat32", "filesystem_name": "FAT32", "whole_disks": {"disk0"}}
        usage = shutil._ntuple_diskusage(16 * 1024 ** 3, 0, 16 * 1024 ** 3)
        with mock.patch("recoverx.imaging.volume_info_for_path", return_value=vol), \
             mock.patch("recoverx.imaging.shutil.disk_usage", return_value=usage):
            self.assertIn("FAT32", imaging.check_destination(small, self.tmpdir, "small.dd"))

    def test_rejects_existing_file_bad_ext_and_low_space(self):
        existing = os.path.join(self.tmpdir, "taken.img")
        open(existing, "wb").close()
        with self.assertRaises(imaging.DestinationError):
            self._run_check("taken.img")
        with self.assertRaises(imaging.DestinationError):
            self._run_check("card.iso")
        with self.assertRaises(imaging.DestinationError):
            self._run_check("card.img", free=4 * 1024 ** 3)
        with self.assertRaises(imaging.DestinationError):
            imaging.check_destination(self.disk, r"\\.\PhysicalDrive9", "card.img")


class TestImagingHelper(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="rx-test-helper-")

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_is_valid_source(self):
        self.assertTrue(imaging_helper.is_valid_source("/dev/rdisk4", "darwin"))
        self.assertFalse(imaging_helper.is_valid_source("/dev/disk4", "darwin"))
        self.assertFalse(imaging_helper.is_valid_source("/dev/rdisk4s1", "darwin"))
        self.assertTrue(imaging_helper.is_valid_source(r"\\.\PhysicalDrive2", "win32"))
        self.assertFalse(imaging_helper.is_valid_source("C:\\", "win32"))

    def test_validate_tcp_token_file(self):
        tok = os.path.join(self.tmpdir, "tok")
        with open(tok, "w") as fh:
            fh.write("secret")
        args = imaging_helper.parse_args([
            "--source", r"\\.\PhysicalDrive1",
            "--tcp-port", "5555",
            "--tcp-token-file", tok,
            "--size", "1024",
            "--block-size", "512",
            "--progress", os.path.join(self.tmpdir, "p.json"),
            "--cancel", os.path.join(self.tmpdir, "cancel"),
        ])
        with mock.patch.object(imaging_helper.sys, "platform", "win32"):
            imaging_helper.validate(args)

    def test_end_to_end_copy_and_sidecars(self):
        src = os.path.join(self.tmpdir, "source.bin")
        dst = os.path.join(self.tmpdir, "out.img")
        prog = os.path.join(self.tmpdir, "prog.json")
        cancel = os.path.join(self.tmpdir, "cancel")
        payload = os.urandom(64 * 1024)
        with open(src, "wb") as fh:
            fh.write(payload)

        with mock.patch("recoverx.imaging_helper.is_valid_source", return_value=True):
            rc = imaging_helper.main([
                "--source", src,
                "--dest", dst,
                "--size", str(len(payload)),
                "--block-size", "512",
                "--progress", prog,
                "--cancel", cancel,
            ])

        self.assertEqual(rc, 0)
        with open(dst, "rb") as fh:
            copied = fh.read()
        self.assertEqual(copied, payload)

        expected_sha = hashlib.sha256(payload).hexdigest()
        with open(dst + ".sha256") as fh:
            self.assertIn(expected_sha, fh.read())
        with open(dst + ".log.json") as fh:
            log = json.load(fh)
        self.assertEqual(log["state"], "completed")
        self.assertEqual(log["sha256"], expected_sha)
        self.assertEqual(log["unreadable_sectors"], 0)

    def test_cancel_during_read_slow_stops_and_deletes_partial(self):
        src = os.path.join(self.tmpdir, "bad.bin")
        dst = os.path.join(self.tmpdir, "cancelled.img")
        prog = os.path.join(self.tmpdir, "prog.json")
        cancel = os.path.join(self.tmpdir, "cancel")
        with open(src, "wb") as fh:
            fh.write(b"\x01" * (32 * 512))

        calls = {"n": 0}
        real_read = os.read

        def flaky_read(fd, n):
            calls["n"] += 1
            if n > 512:
                raise OSError(5, "Simulated chunk I/O error")
            if calls["n"] >= 3:
                open(cancel, "w").close()
                raise OSError(5, "Simulated sector timeout")
            return real_read(fd, n)

        with mock.patch("recoverx.imaging_helper.is_valid_source", return_value=True), \
             mock.patch("recoverx.imaging_helper.os.read", side_effect=flaky_read):
            rc = imaging_helper.main([
                "--source", src,
                "--dest", dst,
                "--size", str(32 * 512),
                "--block-size", "512",
                "--progress", prog,
                "--cancel", cancel,
            ])

        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(dst))
        with open(prog) as fh:
            st = json.load(fh)
        self.assertEqual(st["state"], "cancelled")

    def test_status_update_retries_windows_access_denied(self):
        prog = os.path.join(self.tmpdir, "prog.json")
        st = imaging_helper.Status(prog)
        real_replace = os.replace
        attempts = {"n": 0}

        def flaky_replace(src, dst):
            attempts["n"] += 1
            if attempts["n"] <= 2:
                raise PermissionError(13, "Access is denied")
            return real_replace(src, dst)

        with mock.patch("recoverx.imaging_helper.os.replace", side_effect=flaky_replace), \
             mock.patch("recoverx.imaging_helper.time.sleep"):
            st.update(state="imaging", bytes_done=512)

        self.assertEqual(attempts["n"], 3)
        with open(prog) as fh:
            self.assertEqual(json.load(fh)["state"], "imaging")

    def test_non_critical_status_lock_does_not_abort_imaging(self):
        src = os.path.join(self.tmpdir, "source2.bin")
        dst = os.path.join(self.tmpdir, "out2.img")
        prog = os.path.join(self.tmpdir, "prog2.json")
        cancel = os.path.join(self.tmpdir, "cancel2")
        payload = os.urandom(32 * 1024)
        with open(src, "wb") as fh:
            fh.write(payload)

        real_update = imaging_helper.Status.update

        def wrapped_update(status_obj, critical=True, **kw):
            if not critical:
                with mock.patch(
                    "recoverx.imaging_helper.os.replace",
                    side_effect=PermissionError(13, "Transient WinError 5 lock"),
                ), mock.patch("recoverx.imaging_helper.time.sleep"):
                    return real_update(status_obj, critical=False, **kw)
            return real_update(status_obj, critical=critical, **kw)

        with mock.patch("recoverx.imaging_helper.is_valid_source", return_value=True), \
             mock.patch.object(imaging_helper.Status, "update", wrapped_update):
            rc = imaging_helper.main([
                "--source", src,
                "--dest", dst,
                "--size", str(len(payload)),
                "--block-size", "512",
                "--progress", prog,
                "--cancel", cancel,
            ])

        self.assertEqual(rc, 0)
        with open(dst, "rb") as fh:
            self.assertEqual(fh.read(), payload)


if __name__ == "__main__":
    unittest.main()
