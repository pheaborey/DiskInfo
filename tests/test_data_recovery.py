import ctypes
import io
import ntpath
import os
import tempfile
import threading
import unittest
from contextlib import nullcontext
from unittest.mock import patch

from dissect.ntfs.c_ntfs import ATTRIBUTE_TYPE_CODE

from data_recovery import (
    RecoveryError,
    _WindowsVolumeReader,
    build_ntfs_result_tree,
    merge_recovery_candidates,
    normalize_drive_letter,
    recover_selected_ntfs_items,
    scan_deleted_ntfs_items,
)


class FakeWin32Function:
    def __init__(self, function):
        self._function = function

    def __call__(self, *args):
        return self._function(*args)


class FakeKernel32:
    def __init__(self, contents, sector_size=512):
        self.contents = contents
        self.sector_size = sector_size
        self.position = 0
        self.read_requests = []
        self.CreateFileW = FakeWin32Function(lambda *_args: 123)
        self.ReadFile = FakeWin32Function(self._read)
        self.SetFilePointerEx = FakeWin32Function(self._seek)
        self.GetFileSizeEx = FakeWin32Function(self._size)
        self.GetDiskFreeSpaceW = FakeWin32Function(self._disk_space)
        self.CloseHandle = FakeWin32Function(lambda _handle: True)

    def _read(self, _handle, buffer, requested, bytes_read, _overlapped):
        self.read_requests.append((self.position, requested))
        if (
            self.position % self.sector_size
            or requested % self.sector_size
            or ctypes.addressof(buffer) % self.sector_size
        ):
            raise AssertionError("Raw reads must be sector-aligned.")
        data = self.contents[self.position:self.position + requested]
        if data:
            ctypes.memmove(buffer, data, len(data))
        self.position += len(data)
        bytes_read._obj.value = len(data)
        return True

    def _seek(self, _handle, distance, position, origin):
        offset = distance.value if hasattr(distance, "value") else distance
        self.position = offset if origin == 0 else self.position + offset
        position._obj.value = self.position
        return True

    def _size(self, _handle, size):
        size._obj.value = len(self.contents)
        return True

    def _disk_space(
        self, _root, _sectors_per_cluster, bytes_per_sector, _free_clusters,
        _total_clusters,
    ):
        bytes_per_sector._obj.value = self.sector_size
        return True


class FakeNameAttribute:
    def __init__(self, name, full_path):
        self.file_name = name
        self.full_path_value = full_path
        self.attribute = type("NameValue", (), {"flags": 1})()

    def full_path(self):
        return self.full_path_value


class FakeDataAttributes:
    def __init__(self, size):
        self._size = size
        self.header = type("DataHeader", (), {"flags": 0})()

    def size(self):
        return self._size

    def __iter__(self):
        return iter((self,))


class FakeAttributeMap:
    def __init__(self, filename=None, data_size=None):
        self.filename = filename
        self.data_size = data_size

    def __getitem__(self, attribute_type):
        if attribute_type == ATTRIBUTE_TYPE_CODE.FILE_NAME and self.filename:
            return [self.filename]
        return []

    def find(self, name, attribute_type):
        if (
            name == ""
            and attribute_type == ATTRIBUTE_TYPE_CODE.DATA
            and self.data_size is not None
        ):
            return FakeDataAttributes(self.data_size)
        return []


class FakeRecord:
    def __init__(
        self, number, name=None, path=None, data=None, is_dir=False,
        in_use=False, sequence=1,
    ):
        self.segment = number
        self.header = type(
            "RecordHeader",
            (),
            {"Flags": (2 if is_dir else 0) | (1 if in_use else 0), "SequenceNumber": sequence},
        )()
        self.attributes = FakeAttributeMap(
            FakeNameAttribute(name, path) if name else None,
            None if is_dir or data is None else len(data),
        )
        self._data = data or b""

    def is_dir(self):
        return bool(self.header.Flags & 2)

    def open(self):
        return io.BytesIO(self._data)


class FakeMft:
    def __init__(self, records, total_records=20, record_size=1024):
        self.records = records
        self.total_records = total_records
        self.record_size = record_size

    def __call__(self, _record_number):
        return type(
            "MftFile",
            (),
            {"size": lambda _self: self.total_records * self.record_size},
        )()

    def get(self, record_number):
        if record_number not in self.records:
            raise ValueError("Invalid test record")
        return self.records[record_number]


class FakeFilesystem:
    _record_size = 1024

    def __init__(self, records):
        self.mft = FakeMft(records)


class DriveLetterTests(unittest.TestCase):
    def test_normalizes_drive_paths(self):
        self.assertEqual(normalize_drive_letter(" e:\\ "), "E:")
        self.assertEqual(normalize_drive_letter("F:"), "F:")

    def test_rejects_invalid_drive_path(self):
        with self.assertRaises(ValueError):
            normalize_drive_letter("E:\\folder")


class WindowsVolumeReaderTests(unittest.TestCase):
    @patch("data_recovery.ctypes.WinDLL")
    def test_reads_and_seeks_using_windows_handle_api(self, win_dll):
        kernel = FakeKernel32(b"NTFS volume", sector_size=4096)
        win_dll.return_value = kernel

        reader = _WindowsVolumeReader(r"\\.\E:")

        self.assertEqual(reader.read(4), b"NTFS")
        self.assertEqual(reader.seek(-6, os.SEEK_END), 5)
        self.assertEqual(reader.read(6), b"volume")
        reader.close()
        self.assertTrue(kernel.read_requests)
        self.assertTrue(
            all(
                offset % 4096 == 0 and size % 4096 == 0
                for offset, size in kernel.read_requests
            )
        )


class NtfsRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.records = {
            16: FakeRecord(16, "notes.txt", "Users\\Name\\notes.txt", b"notes"),
            17: FakeRecord(17, "Docs", "Users\\Name\\Docs", is_dir=True),
            18: FakeRecord(
                18, "active.txt", "Users\\Name\\active.txt", b"active", in_use=True
            ),
            19: FakeRecord(19, "other.txt", "Users\\other.txt", b"other"),
        }
        self.filesystem = FakeFilesystem(self.records)

    @patch("data_recovery._open_ntfs_volume")
    def test_scans_deleted_mft_records_and_reports_percent(self, open_volume):
        self.filesystem.mft.total_records = 600
        open_volume.return_value = nullcontext(self.filesystem)
        progress = []

        result = scan_deleted_ntfs_items(
            "E:",
            on_progress=lambda percent, stage: progress.append((percent, stage)),
        )

        self.assertEqual(
            [item["name"] for item in result["items"]],
            ["notes.txt", "Docs", "other.txt"],
        )
        self.assertEqual(result["records_scanned"], result["records_total"])
        self.assertEqual(progress[0][0], 0)
        self.assertEqual(progress[-1][0], 100)
        percentages = [percent for percent, _stage in progress]
        self.assertTrue(any(0 < percent < 100 for percent in percentages))
        self.assertEqual(percentages, sorted(percentages))
        self.assertIn("MFT", progress[-1][1])

    @patch("data_recovery._open_ntfs_volume")
    def test_scan_filter_limits_candidates(self, open_volume):
        open_volume.return_value = nullcontext(self.filesystem)

        result = scan_deleted_ntfs_items(
            "E:",
            scan_filter={"kind": "type", "value": "txt"},
        )

        self.assertEqual(
            [item["name"] for item in result["items"]],
            ["notes.txt", "other.txt"],
        )

    @patch("data_recovery._open_ntfs_volume")
    def test_canceled_scan_returns_partial_results(self, open_volume):
        open_volume.return_value = nullcontext(self.filesystem)
        cancel_event = threading.Event()
        cancel_event.set()

        result = scan_deleted_ntfs_items(
            "E:", cancel_event=cancel_event
        )

        self.assertTrue(result["cancelled"])
        self.assertEqual(result["items"], [])
        self.assertEqual(result["records_scanned"], 0)

    def test_scan_needs_only_a_source_volume(self):
        with patch(
            "data_recovery._open_ntfs_volume",
            return_value=nullcontext(self.filesystem),
        ):
            result = scan_deleted_ntfs_items("E:")
        self.assertEqual(result["source"], "E:")

    def test_builds_selectable_hierarchical_tree(self):
        candidates = [
            {
                "name": "notes.txt",
                "relative_path": "Users\\Name\\notes.txt",
                "is_dir": False,
                "size_bytes": 5,
            },
            {
                "name": "Docs",
                "relative_path": "Users\\Name\\Docs",
                "is_dir": True,
                "size_bytes": 0,
            },
        ]

        items = build_ntfs_result_tree(candidates, "E:")

        self.assertEqual(items[0]["name"], "Deleted items on E:")
        self.assertTrue(items[0]["is_dir"])
        self.assertIn(
            "Users\\Name\\notes.txt",
            [item["relative_path"] for item in items],
        )

    def test_merge_keeps_unrestored_results_and_prefers_current_scan(self):
        previous = [
            {
                "record_number": 16,
                "sequence_number": 1,
                "relative_path": "old.txt",
                "name": "old.txt",
                "is_dir": False,
                "size_bytes": 1,
            },
            {
                "record_number": 17,
                "sequence_number": 1,
                "relative_path": "same.txt",
                "name": "same.txt",
                "is_dir": False,
                "size_bytes": 1,
            },
        ]
        current = [
            {
                "record_number": 23,
                "sequence_number": 2,
                "relative_path": "same.txt",
                "name": "same.txt",
                "is_dir": False,
                "size_bytes": 1,
            }
        ]

        merged = merge_recovery_candidates(previous, current)

        self.assertEqual(len(merged), 2)
        old = next(item for item in merged if item["relative_path"] == "old.txt")
        fresh = next(item for item in merged if item["relative_path"] == "same.txt")
        self.assertTrue(old["previous_scan"])
        self.assertEqual(fresh["record_number"], 23)
        self.assertNotIn("previous_scan", fresh)
        tree = build_ntfs_result_tree(merged, "E:")
        old_node = next(item for item in tree if item["relative_path"] == "old.txt")
        self.assertTrue(old_node["previous_scan"])

    @patch("data_recovery._open_ntfs_volume")
    def test_restores_selected_folder_and_avoids_duplicate_child_copy(self, open_volume):
        open_volume.return_value = nullcontext(self.filesystem)
        self.records[16] = FakeRecord(
            16, "notes.txt", "Users\\Name\\Docs\\notes.txt", b"notes"
        )
        self.records[17] = FakeRecord(
            17, "more.txt", "Users\\Name\\Docs\\more.txt", b"more"
        )
        candidates = [
            {
                "record_number": 16,
                "sequence_number": 1,
                "name": "notes.txt",
                "relative_path": "Users\\Name\\Docs\\notes.txt",
                "is_dir": False,
                "size_bytes": 5,
            },
            {
                "record_number": 17,
                "sequence_number": 1,
                "name": "more.txt",
                "relative_path": "Users\\Name\\Docs\\more.txt",
                "is_dir": False,
                "size_bytes": 4,
            },
        ]
        tree = build_ntfs_result_tree(candidates, "E:")
        selected = [
            next(item for item in tree if item["relative_path"] == "Users\\Name\\Docs"),
            next(item for item in tree if item["relative_path"].endswith("notes.txt")),
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            destination = os.path.join(temp_dir, "Restored")
            source = ntpath.splitdrive(temp_dir)[0]

            result = recover_selected_ntfs_items(
                source, selected, candidates, destination
            )

            self.assertEqual(result["files_restored"], 2)
            self.assertEqual(result["bytes_restored"], 9)
            self.assertEqual(
                result["restored_records"],
                [(16, 1), (17, 1)],
            )
            self.assertTrue(os.path.isfile(os.path.join(
                destination, "Users", "Name", "Docs", "notes.txt"
            )))
            self.assertTrue(os.path.isfile(os.path.join(
                destination, "Users", "Name", "Docs", "more.txt"
            )))

    @patch("data_recovery._open_ntfs_volume")
    def test_refuses_a_reused_source_record(self, open_volume):
        open_volume.return_value = nullcontext(self.filesystem)
        item = {
            "relative_path": "Users\\Name\\notes.txt",
            "is_dir": False,
            "candidate": self.records[16],
        }
        candidate = {
            "record_number": 16,
            "sequence_number": 99,
            "name": "notes.txt",
            "relative_path": "Users\\Name\\notes.txt",
            "is_dir": False,
            "size_bytes": 5,
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            source = ntpath.splitdrive(temp_dir)[0]
            with self.assertRaisesRegex(RecoveryError, "changed after scanning"):
                recover_selected_ntfs_items(
                    source, [item], [candidate], os.path.join(temp_dir, "Restored"),
                )

    @patch("data_recovery._open_ntfs_volume")
    def test_opens_source_streams_before_creating_restore_folder(self, open_volume):
        open_volume.return_value = nullcontext(self.filesystem)
        candidate = {
            "record_number": 16,
            "sequence_number": 1,
            "name": "notes.txt",
            "relative_path": "notes.txt",
            "is_dir": False,
            "size_bytes": 5,
        }
        selected = {
            "relative_path": "notes.txt",
            "is_dir": False,
            "candidate": candidate,
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            destination = os.path.join(temp_dir, "Restored")
            source = ntpath.splitdrive(temp_dir)[0]
            original_makedirs = os.makedirs

            def create_restore_folder(path, *args, **kwargs):
                if os.path.normcase(path) == os.path.normcase(destination):
                    self.records[16].header.Flags |= 0x01
                    self.records[16]._data = b"xxxxx"
                return original_makedirs(path, *args, **kwargs)

            with patch("data_recovery.os.makedirs", side_effect=create_restore_folder):
                result = recover_selected_ntfs_items(
                    source, [selected], [candidate], destination
                )

            self.assertEqual(result["files_restored"], 1)
            with open(os.path.join(destination, "notes.txt"), "rb") as restored:
                self.assertEqual(restored.read(), b"notes")

    @patch("data_recovery._open_ntfs_volume")
    def test_incomplete_source_data_is_rejected_before_output_is_created(self, open_volume):
        open_volume.return_value = nullcontext(self.filesystem)
        self.records[16]._data = b"note"
        candidate = {
            "record_number": 16,
            "sequence_number": 1,
            "name": "notes.txt",
            "relative_path": "notes.txt",
            "is_dir": False,
            "size_bytes": 5,
        }
        selected = {
            "relative_path": "notes.txt",
            "is_dir": False,
            "candidate": candidate,
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            destination = os.path.join(temp_dir, "Restored")
            source = ntpath.splitdrive(temp_dir)[0]
            with self.assertRaisesRegex(RecoveryError, "read 4 of 5 bytes"):
                recover_selected_ntfs_items(
                    source, [selected], [candidate], destination
                )
            self.assertFalse(os.path.exists(destination))

    @patch("data_recovery._open_ntfs_volume")
    def test_photo_restore_reports_invalid_image_data(self, open_volume):
        from PIL import Image

        open_volume.return_value = nullcontext(self.filesystem)
        self.records[16] = FakeRecord(
            16, "broken.jpg", "broken.jpg", b"not a valid JPEG"
        )
        candidate = {
            "record_number": 16,
            "sequence_number": 1,
            "name": "broken.jpg",
            "relative_path": "broken.jpg",
            "is_dir": False,
            "size_bytes": len(b"not a valid JPEG"),
        }
        selected = {
            "relative_path": "broken.jpg",
            "is_dir": False,
            "candidate": candidate,
        }
        valid_image = io.BytesIO()
        Image.new("RGB", (2, 2), "red").save(valid_image, format="JPEG")
        valid_data = valid_image.getvalue()
        self.records[17] = FakeRecord(17, "valid.jpg", "valid.jpg", valid_data)
        valid_candidate = {
            "record_number": 17,
            "sequence_number": 1,
            "name": "valid.jpg",
            "relative_path": "valid.jpg",
            "is_dir": False,
            "size_bytes": len(valid_data),
        }
        valid_selected = {
            "relative_path": "valid.jpg",
            "is_dir": False,
            "candidate": valid_candidate,
        }

        with tempfile.TemporaryDirectory() as temp_dir:
            source = ntpath.splitdrive(temp_dir)[0]
            broken_result = recover_selected_ntfs_items(
                source, [selected], [candidate], os.path.join(temp_dir, "Broken")
            )
            valid_result = recover_selected_ntfs_items(
                source,
                [valid_selected],
                [valid_candidate],
                os.path.join(temp_dir, "Valid"),
            )

        self.assertEqual(len(broken_result["integrity_issues"]), 1)
        self.assertEqual(broken_result["integrity_issues"][0]["name"], "broken.jpg")
        self.assertEqual(valid_result["integrity_issues"], [])

    def test_rejects_restore_folder_outside_source_drive(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_drive = ntpath.splitdrive(temp_dir)[0]
            source = "Z:" if temp_drive.upper() != "Z:" else "Y:"
            with self.assertRaisesRegex(RecoveryError, "on the source volume"):
                recover_selected_ntfs_items(
                    source, [], [], os.path.join(temp_dir, "Restored")
                )

    @patch("data_recovery._open_ntfs_volume")
    def test_restores_an_empty_deleted_folder(self, open_volume):
        open_volume.return_value = nullcontext(self.filesystem)
        candidate = {
            "record_number": 17,
            "sequence_number": 1,
            "name": "Docs",
            "relative_path": "Users\\Name\\Docs",
            "is_dir": True,
            "size_bytes": 0,
        }
        tree = build_ntfs_result_tree([candidate], "E:")
        selected = next(
            item for item in tree if item["relative_path"] == "Users\\Name\\Docs"
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            destination = os.path.join(temp_dir, "Restored")
            source = ntpath.splitdrive(temp_dir)[0]

            result = recover_selected_ntfs_items(
                source, [selected], [candidate], destination
            )

            self.assertEqual(result["files_restored"], 0)
            self.assertEqual(result["folders_created"], 1)
            self.assertTrue(os.path.isdir(os.path.join(
                destination, "Users", "Name", "Docs"
            )))


if __name__ == "__main__":
    unittest.main()
