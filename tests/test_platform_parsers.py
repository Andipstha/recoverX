"""Unit tests for macOS diskutil plist filtering and Windows CIM/PowerShell JSON parsing."""

import json
import unittest

from recoverx.platform.macos import _disk_from_info
from recoverx.platform.windows import parse_windows_disks_json, parse_windows_volume_json


class TestMacOSDiskParser(unittest.TestCase):
    def test_accepts_builtin_sdxc_reader(self):
        info = {
            "MediaName": "Built In SDXC Reader",
            "TotalSize": 125_671_833_600,
            "Protocol": "Secure Digital",
            "DeviceBlockSize": 512,
            "Internal": True,
            "RemovableMediaOrExternalDevice": True,
            "WholeDisk": True,
            "WritableMedia": True,
        }
        disk = _disk_from_info("disk4", info)
        self.assertIsNotNone(disk)
        self.assertEqual(disk.id, "disk4")
        self.assertEqual(disk.raw, "/dev/rdisk4")
        self.assertEqual(disk.device, "/dev/disk4")
        self.assertEqual(disk.size, 125_671_833_600)
        self.assertFalse(disk.readonly)

    def test_rejects_virtual_internal_and_partitions(self):
        base = {
            "MediaName": "Disk",
            "TotalSize": 100_000_000,
            "WholeDisk": True,
            "RemovableMediaOrExternalDevice": True,
        }
        self.assertIsNone(_disk_from_info("disk1", {**base, "VirtualOrPhysical": "Virtual"}))
        self.assertIsNone(_disk_from_info("disk2", {**base, "BusProtocol": "Disk Image"}))
        self.assertIsNone(_disk_from_info("disk0", {**base, "OSInternalMedia": True}))
        self.assertIsNone(_disk_from_info("disk3", {**base, "APFSContainerReference": "disk0s2"}))
        self.assertIsNone(_disk_from_info("disk4s1", {**base, "PartitionMapPartition": True}))
        self.assertIsNone(_disk_from_info("disk0", {
            "MediaName": "APPLE SSD",
            "TotalSize": 500_000_000_000,
            "Internal": True,
            "RemovableMediaOrExternalDevice": False,
        }))


class TestWindowsDiskParsers(unittest.TestCase):
    def test_accepts_usb_sd_and_removable_pcie(self):
        rows = [
            {
                "Number": 0,
                "FriendlyName": "NVMe OS",
                "Size": 512_000_000_000,
                "BusType": "NVMe",
                "Removable": False,
                "IsBoot": True,
                "IsSystem": True,
                "IsOffline": False,
                "IsReadOnly": False,
                "LogicalSectorSize": 512,
            },
            {
                "Number": 1,
                "FriendlyName": "SanDisk Extreme",
                "Size": 128_000_000_000,
                "BusType": "USB",
                "Removable": True,
                "IsBoot": False,
                "IsSystem": False,
                "IsOffline": False,
                "IsReadOnly": False,
                "LogicalSectorSize": 512,
            },
            {
                "Number": 2,
                "FriendlyName": "Realtek PCIE CardReader",
                "Size": 64_000_000_000,
                "BusType": "RAID",
                "Removable": True,
                "IsBoot": False,
                "IsSystem": False,
                "IsOffline": False,
                "IsReadOnly": True,
                "LogicalSectorSize": 512,
            },
        ]
        disks = parse_windows_disks_json(json.dumps(rows))
        self.assertEqual([d.id for d in disks], ["PhysicalDrive1", "PhysicalDrive2"])
        self.assertEqual(disks[0].raw, r"\\.\PhysicalDrive1")
        self.assertTrue(disks[1].readonly)

    def test_handles_single_object_and_volume_mapping(self):
        single = {
            "Number": 3,
            "FriendlyName": "SD Card",
            "Size": 32_000_000_000,
            "BusType": "SD",
            "IsBoot": False,
            "IsSystem": False,
            "IsOffline": False,
            "LogicalSectorSize": 512,
        }
        disks = parse_windows_disks_json(json.dumps(single))
        self.assertEqual(len(disks), 1)
        self.assertEqual(disks[0].id, "PhysicalDrive3")

        vol = parse_windows_volume_json('{"DiskNumber": 3, "FileSystem": "exFAT"}', "E:\\")
        self.assertEqual(vol["filesystem"], "exfat")
        self.assertEqual(vol["whole_disks"], {"PhysicalDrive3"})


if __name__ == "__main__":
    unittest.main()
