"""Unit tests for recovered-file scanning, Sony ARW preview & EXIF extraction, thumbnail cache LRU, and safe export."""

import io
import os
import shutil
import struct
import tempfile
import unittest

from PIL import Image

from recoverx import browser


def _make_jpeg(path: str, dt: str = "2026:11:20 16:42:08"):
    im = Image.new("RGB", (320, 240), (40, 80, 120))
    ex = im.getexif()
    ex[271] = "SONY"
    ex[272] = "ILCE-7M4"
    ex[306] = dt
    sub = ex.get_ifd(0x8769)
    sub[36867] = dt
    sub[33437] = 2.8
    sub[33434] = 1 / 250
    sub[34855] = 400
    im.save(path, format="JPEG", quality=90, exif=ex.tobytes())


def _make_synthetic_arw(path: str, dt: str = "2026:11:20 16:45:12"):
    im = Image.new("RGB", (400, 260), (90, 50, 100))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=88)
    blob = buf.getvalue()

    make_b = b"SONY\x00\x00"
    model_b = b"ILCE-7M4\x00\x00"
    dt_b = dt.encode("ascii") + b"\x00"
    ifd0_off = 8
    cnt = 7
    str_off = ifd0_off + 2 + cnt * 12 + 4
    make_off = str_off
    model_off = make_off + len(make_b)
    dt_off = model_off + len(model_b)
    blob_off = dt_off + len(dt_b)

    ifd0 = struct.pack("<H", cnt)
    ifd0 += struct.pack("<HHII", 256, 4, 1, 7008)
    ifd0 += struct.pack("<HHII", 257, 4, 1, 4672)
    ifd0 += struct.pack("<HHII", 271, 2, len(make_b), make_off)
    ifd0 += struct.pack("<HHII", 272, 2, len(model_b), model_off)
    ifd0 += struct.pack("<HHII", 306, 2, len(dt_b), dt_off)
    ifd0 += struct.pack("<HHII", 0x0201, 4, 1, blob_off)
    ifd0 += struct.pack("<HHII", 0x0202, 4, 1, len(blob))
    ifd0 += struct.pack("<I", 0)
    with open(path, "wb") as fh:
        fh.write(b"II" + struct.pack("<HI", 42, ifd0_off) + ifd0 + make_b + model_b + dt_b + blob)


class TestBrowser(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="rx-test-brw-")
        self.rec_dir = os.path.join(self.tmpdir, "job_1", "recup_dir.1")
        self.cache_dir = os.path.join(self.tmpdir, "cache")
        os.makedirs(self.rec_dir)
        os.makedirs(self.cache_dir)

        self.jpg = os.path.join(self.rec_dir, "f001.jpg")
        self.arw = os.path.join(self.rec_dir, "f002.arw")
        _make_jpeg(self.jpg)
        _make_synthetic_arw(self.arw)
        # Ignored metadata files
        for ignored in ("report.xml", "photorec.ses", "job.json", ".DS_Store", "card.img.sha256"):
            open(os.path.join(self.rec_dir, ignored), "wb").close()

    def tearDown(self):
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_scan_filters_metadata_files(self):
        files = browser.scan_recovered_folder(os.path.join(self.tmpdir, "job_1"))
        self.assertEqual([f.name for f in files], ["f001.jpg", "f002.arw"])
        self.assertEqual([f.category for f in files], ["jpg", "raw"])

    def test_metadata_and_embedded_jpeg_preview(self):
        m_jpg = browser.extract_metadata(self.jpg)
        self.assertEqual((m_jpg.width, m_jpg.height), (320, 240))
        self.assertEqual(m_jpg.camera, "SONY ILCE-7M4")
        self.assertEqual(m_jpg.date_ym, ("2026", "2026-11"))
        self.assertIn("f/2.8", m_jpg.exposure)

        blob = browser.extract_embedded_jpeg(self.arw)
        self.assertIsNotNone(blob)
        self.assertTrue(blob.startswith(b"\xff\xd8\xff"))

        m_arw = browser.extract_metadata(self.arw)
        self.assertEqual((m_arw.width, m_arw.height), (7008, 4672))
        self.assertEqual(m_arw.camera, "SONY ILCE-7M4")
        self.assertEqual(m_arw.date_ym, ("2026", "2026-11"))

        prev = browser.get_preview_path(self.arw, max_px=240, cache_dir=self.cache_dir)
        self.assertIsNotNone(prev)
        self.assertTrue(os.path.isfile(prev))

    def test_prune_thumb_cache_evicts_oldest(self):
        paths = []
        for idx, mtime in enumerate((100.0, 200.0, 300.0, 400.0)):
            p = os.path.join(self.cache_dir, f"t{idx}.jpg")
            with open(p, "wb") as fh:
                fh.write(b"x" * 1000)
            os.utime(p, (mtime, mtime))
            paths.append(p)

        removed = browser.prune_thumb_cache(self.cache_dir, max_bytes=2500)
        self.assertEqual(removed, 2)
        self.assertFalse(os.path.exists(paths[0]))
        self.assertFalse(os.path.exists(paths[1]))
        self.assertTrue(os.path.exists(paths[2]))
        self.assertTrue(os.path.exists(paths[3]))

    def test_export_modes_and_collision_rename(self):
        files = browser.scan_recovered_folder(os.path.join(self.tmpdir, "job_1"))
        dest = os.path.join(self.tmpdir, "export")
        os.makedirs(dest)

        p1 = browser.export_file(files[0], dest, mode="flat")
        p2 = browser.export_file(files[0], dest, mode="flat")
        self.assertEqual(os.path.basename(p1), "f001.jpg")
        self.assertEqual(os.path.basename(p2), "f001_2.jpg")
        # Original file remains untouched
        self.assertTrue(os.path.isfile(self.jpg))

        p_type = browser.export_file(files[1], dest, mode="by_type")
        self.assertTrue(p_type.endswith(os.path.join("ARW", "f002.arw")))

        p_date = browser.export_file(files[1], dest, mode="by_date", meta_cache={})
        self.assertTrue(p_date.endswith(os.path.join("2026", "2026-11", "f002.arw")))


if __name__ == "__main__":
    unittest.main()
