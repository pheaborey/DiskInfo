"""In-app NTFS deleted-file scanning and recovery."""

import ctypes
import io
import ntpath
import os
import re
import struct
import tempfile
import time
from contextlib import ExitStack, contextmanager, nullcontext
from ctypes import wintypes
from typing import Callable, Dict, Optional


class RecoveryError(RuntimeError):
    """A recovery request could not be started or completed."""


class _WindowsVolumeReader:
    """Seekable, read-only handle for a Windows volume device."""

    def __init__(self, path: str):
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel32.CreateFileW.argtypes = (
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.HANDLE,
        )
        self._kernel32.CreateFileW.restype = wintypes.HANDLE
        self._kernel32.ReadFile.argtypes = (
            wintypes.HANDLE,
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
            wintypes.LPVOID,
        )
        self._kernel32.ReadFile.restype = wintypes.BOOL
        self._kernel32.SetFilePointerEx.argtypes = (
            wintypes.HANDLE,
            ctypes.c_longlong,
            ctypes.POINTER(ctypes.c_longlong),
            wintypes.DWORD,
        )
        self._kernel32.SetFilePointerEx.restype = wintypes.BOOL
        self._kernel32.GetFileSizeEx.argtypes = (
            wintypes.HANDLE,
            ctypes.POINTER(ctypes.c_longlong),
        )
        self._kernel32.GetFileSizeEx.restype = wintypes.BOOL
        self._kernel32.GetDiskFreeSpaceW.argtypes = (
            wintypes.LPCWSTR,
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
            ctypes.POINTER(wintypes.DWORD),
        )
        self._kernel32.GetDiskFreeSpaceW.restype = wintypes.BOOL
        self._kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        self._kernel32.CloseHandle.restype = wintypes.BOOL

        self._handle = self._kernel32.CreateFileW(
            path,
            0x80000000,
            0x00000001 | 0x00000002 | 0x00000004,
            None,
            3,
            0x00000080,
            None,
        )
        if self._handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        root_path = path[4:] + "\\" if path.startswith("\\\\.\\") else path
        sectors_per_cluster = wintypes.DWORD()
        bytes_per_sector = wintypes.DWORD()
        free_clusters = wintypes.DWORD()
        total_clusters = wintypes.DWORD()
        if not self._kernel32.GetDiskFreeSpaceW(
            root_path,
            ctypes.byref(sectors_per_cluster),
            ctypes.byref(bytes_per_sector),
            ctypes.byref(free_clusters),
            ctypes.byref(total_clusters),
        ):
            error = ctypes.WinError(ctypes.get_last_error())
            self._kernel32.CloseHandle(self._handle)
            raise error
        if not bytes_per_sector.value:
            self._kernel32.CloseHandle(self._handle)
            raise OSError("Windows reported an invalid volume sector size.")
        self._sector_size = bytes_per_sector.value
        self._position = 0
        self._closed = False

    def tell(self):
        return self._position

    def seek(self, offset, whence=io.SEEK_SET):
        if whence == io.SEEK_CUR:
            offset += self._position
        elif whence == io.SEEK_END:
            size = ctypes.c_longlong()
            if not self._kernel32.GetFileSizeEx(self._handle, ctypes.byref(size)):
                raise ctypes.WinError(ctypes.get_last_error())
            offset += size.value
        elif whence != io.SEEK_SET:
            raise ValueError("Invalid seek mode.")
        if offset < 0:
            raise OSError("Cannot seek before the start of the source volume.")

        self._position = offset
        return self._position

    def read(self, size=-1):
        if self._closed:
            raise ValueError("I/O operation on a closed volume.")
        if size == 0:
            return b""
        remaining = None if size is None or size < 0 else size
        chunks = []
        while remaining is None or remaining > 0:
            requested = 1024 * 1024 if remaining is None else min(remaining, 1024 * 1024)
            logical_position = self._position
            aligned_position = (
                logical_position - logical_position % self._sector_size
            )
            prefix = logical_position - aligned_position
            aligned_size = (
                (prefix + requested + self._sector_size - 1) // self._sector_size
            ) * self._sector_size
            position = ctypes.c_longlong()
            if not self._kernel32.SetFilePointerEx(
                self._handle,
                aligned_position,
                ctypes.byref(position),
                io.SEEK_SET,
            ):
                raise ctypes.WinError(ctypes.get_last_error())
            raw_buffer = ctypes.create_string_buffer(
                aligned_size + self._sector_size - 1
            )
            buffer_address = ctypes.addressof(raw_buffer)
            aligned_address = (
                (buffer_address + self._sector_size - 1) // self._sector_size
            ) * self._sector_size
            buffer = (ctypes.c_char * aligned_size).from_address(aligned_address)
            bytes_read = wintypes.DWORD()
            if not self._kernel32.ReadFile(
                self._handle,
                buffer,
                aligned_size,
                ctypes.byref(bytes_read),
                None,
            ):
                error_code = ctypes.get_last_error()
                if error_code == 38:
                    break
                raise ctypes.WinError(error_code)
            if not bytes_read.value:
                break
            available = max(0, bytes_read.value - prefix)
            data = ctypes.string_at(
                aligned_address + prefix, min(requested, available)
            )
            if not data:
                break
            chunks.append(data)
            self._position = logical_position + len(data)
            if remaining is not None:
                remaining -= len(data)
            if len(data) < requested:
                break
        return b"".join(chunks)

    def close(self):
        if not self._closed:
            self._closed = True
            if not self._kernel32.CloseHandle(self._handle):
                raise ctypes.WinError(ctypes.get_last_error())


def normalize_drive_letter(value: str) -> str:
    value = str(value or "").strip()
    match = re.fullmatch(r"([A-Za-z]):(?:\\)?", value)
    if not match:
        raise ValueError("Enter a drive letter such as E:.")
    return f"{match.group(1).upper()}:"


def _validate_source_volume(source: str) -> str:
    try:
        return normalize_drive_letter(source)
    except ValueError as error:
        raise RecoveryError(str(error)) from error


def _validate_scan_filter(scan_filter: Optional[Dict[str, str]]) -> Optional[Dict[str, str]]:
    if not scan_filter:
        return None
    kind = str(scan_filter.get("kind", "")).lower()
    value = str(scan_filter.get("value", "")).strip()
    if kind == "size":
        if not value.isdecimal() or int(value) <= 0:
            raise RecoveryError("Maximum file size must be a positive number of MB.")
    elif kind == "type":
        value = value.lstrip("*.")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
            raise RecoveryError("Enter a file extension such as jpg or docx.")
    elif kind == "name":
        if not value or any(char in value for char in '<>:"/\\|'):
            raise RecoveryError("Enter a file name, not a path.")
    elif kind == "folder":
        if (
            not value
            or re.match(r"^[A-Za-z]:", value)
            or any(char in value for char in '<>"|')
            or ".." in value.replace("/", "\\").split("\\")
        ):
            raise RecoveryError("Enter a valid folder path relative to the source drive.")
        value = value.replace("/", "\\").strip("\\")
    else:
        raise RecoveryError("Choose a supported scan filter.")
    return {"kind": kind, "value": value}


@contextmanager
def _open_ntfs_volume(source: str):
    try:
        from dissect.ntfs import NTFS
        from dissect.ntfs.c_ntfs import ATTRIBUTE_TYPE_CODE
        from dissect.ntfs.exceptions import Error as NtfsError
        from dissect.ntfs.mft import Mft, MftRecord
        from dissect.ntfs.ntfs import _get_dataruns_from_attribute_list
    except (ImportError, ValueError) as error:
        raise RecoveryError(
            "The built-in NTFS recovery engine could not load. Use Python 3.10 through "
            "3.14 and install the project requirements."
        ) from error

    volume_handle = None
    phase = "open the raw source volume"
    try:
        volume_handle = _WindowsVolumeReader(rf"\\.\{source}")
        phase = "read the NTFS boot sector"
        filesystem = NTFS(boot=volume_handle)
        filesystem.fh = volume_handle
        phase = "read the NTFS Master File Table"
        mft_offset = filesystem.boot_sector.MftStartLcn * filesystem.cluster_size
        mft_record = MftRecord.from_fh(volume_handle, mft_offset, ntfs=filesystem)
        filesystem.mft = Mft(mft_record.open(), ntfs=filesystem)
        if ATTRIBUTE_TYPE_CODE.ATTRIBUTE_LIST in mft_record.attributes:
            for datarun in _get_dataruns_from_attribute_list(mft_record):
                filesystem.mft.fh.runlist += datarun
        yield filesystem
    except RecoveryError:
        raise
    except (OSError, EOFError, ValueError, struct.error, NtfsError) as error:
        raise RecoveryError(
            f"Could not {phase}. Check administrator access and that the drive is NTFS: {error}"
        ) from error
    finally:
        if volume_handle is not None:
            try:
                volume_handle.close()
            except OSError as error:
                raise RecoveryError(
                    f"Could not close the read-only NTFS source volume: {error}"
                ) from error


def _safe_relative_path(path: str, fallback_name: str) -> str:
    parts = []
    for part in str(path or "").replace("/", "\\").split("\\"):
        if not part or part in (".", ".."):
            continue
        safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", part).rstrip(" .")
        if not safe:
            continue
        if re.fullmatch(r"(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", safe):
            safe = "_" + safe
        parts.append(safe)
    if not parts:
        parts = [re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", fallback_name) or "Recovered item"]
    return "\\".join(parts)


def _matches_scan_filter(candidate: Dict, scan_filter: Optional[Dict[str, str]]) -> bool:
    if not scan_filter:
        return True
    kind = scan_filter["kind"]
    value = scan_filter["value"]
    if kind == "size":
        return candidate["is_dir"] or candidate["size_bytes"] <= int(value) * 1024 * 1024
    if kind == "type":
        return (
            not candidate["is_dir"]
            and ntpath.splitext(candidate["name"])[1].lstrip(".").casefold() == value.casefold()
        )
    if kind == "name":
        return value.casefold() in candidate["name"].casefold()
    if kind == "folder":
        wanted = ntpath.normcase(value.rstrip("\\"))
        path = ntpath.normcase(candidate["relative_path"])
        return path == wanted or path.startswith(wanted + "\\")
    return False


def scan_deleted_ntfs_items(
    source: str,
    on_progress: Optional[Callable[[int, str], None]] = None,
    scan_filter: Optional[Dict[str, str]] = None,
    cancel_event=None,
):
    """Scan deleted NTFS MFT records without writing to the source volume."""
    source_letter = _validate_source_volume(source)
    scan_filter = _validate_scan_filter(scan_filter)
    try:
        from dissect.ntfs.c_ntfs import ATTRIBUTE_TYPE_CODE, FILE_NAME_DOS, FILE_NUMBER_MFT
        from dissect.ntfs.exceptions import Error as NtfsError
    except (ImportError, ValueError) as error:
        raise RecoveryError(
            "The built-in NTFS recovery engine requires Python 3.10 through 3.14 and the "
            "project requirements."
        ) from error

    started_at = time.monotonic()
    candidates = []
    used_paths = set()
    unreadable_records = 0
    if on_progress:
        on_progress(0, "Scanning NTFS MFT records")

    with _open_ntfs_volume(source_letter) as filesystem:
        record_size = filesystem._record_size
        total_records = filesystem.mft(FILE_NUMBER_MFT).size() // record_size
        if total_records <= 16:
            raise RecoveryError("The source NTFS volume has no usable MFT records.")

        records_scanned = 0
        cancelled = False
        for record_number in range(16, total_records):
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                break
            records_scanned = record_number + 1
            try:
                record = filesystem.mft.get(record_number)
                if record.header.Flags & 0x01:
                    continue
                filenames = [
                    attr for attr in record.attributes[ATTRIBUTE_TYPE_CODE.FILE_NAME]
                    if attr.file_name and attr.attribute.flags != FILE_NAME_DOS
                ]
                if not filenames:
                    continue
                filename = min(
                    filenames,
                    key=lambda attr: (attr.attribute.flags == FILE_NAME_DOS, attr.attribute.flags),
                )
                name = filename.file_name
                is_directory = record.is_dir()
                if is_directory:
                    size = 0
                else:
                    data_attributes = record.attributes.find("", ATTRIBUTE_TYPE_CODE.DATA)
                    if not data_attributes:
                        continue
                    if any(attr.header.flags & 0x4000 for attr in data_attributes):
                        continue
                    size = data_attributes.size()
                relative_path = _safe_relative_path(filename.full_path(), name)
                path_key = ntpath.normcase(relative_path)
                if path_key in used_paths:
                    base, extension = ntpath.splitext(relative_path)
                    relative_path = f"{base} (deleted record {record_number}){extension}"
                    path_key = ntpath.normcase(relative_path)
                used_paths.add(path_key)
                candidate = {
                    "record_number": record_number,
                    "sequence_number": record.header.SequenceNumber,
                    "name": ntpath.basename(relative_path),
                    "relative_path": relative_path,
                    "is_dir": is_directory,
                    "size_bytes": int(size),
                }
                if _matches_scan_filter(candidate, scan_filter):
                    candidates.append(candidate)
            except (NtfsError, EOFError, ValueError, IndexError, struct.error):
                unreadable_records += 1

            if on_progress and (record_number % 256 == 0 or record_number == total_records - 1):
                percent = min(99, int(records_scanned * 100 / total_records))
                on_progress(percent, "Scanning NTFS MFT records")

        if not cancelled:
            records_scanned = total_records
            if on_progress:
                on_progress(100, "NTFS MFT scan complete")

    return {
        "source": source_letter,
        "items": candidates,
        "records_scanned": records_scanned,
        "records_total": total_records,
        "unreadable_records": unreadable_records,
        "cancelled": cancelled,
        "elapsed_seconds": time.monotonic() - started_at,
    }


def build_ntfs_result_tree(candidates, source: str):
    """Build folder nodes for deleted records and their candidate files."""
    root = {
        "name": f"Deleted items on {normalize_drive_letter(source)}",
        "relative_path": "",
        "is_dir": True,
        "size_bytes": None,
        "candidate": None,
    }
    nodes = {"": root}
    result = [root]
    for candidate in sorted(
        candidates,
        key=lambda item: (item["relative_path"].count("\\"), item["relative_path"].casefold()),
    ):
        parts = candidate["relative_path"].split("\\")
        parent_path = ""
        for index, name in enumerate(parts):
            relative_path = name if not parent_path else parent_path + "\\" + name
            key = ntpath.normcase(relative_path)
            node = nodes.get(key)
            is_leaf = index == len(parts) - 1
            is_directory = not is_leaf or candidate["is_dir"]
            if node is None:
                node = {
                    "name": name,
                    "relative_path": relative_path,
                    "is_dir": is_directory,
                    "size_bytes": None if is_directory else candidate["size_bytes"],
                    "candidate": None,
                }
                nodes[key] = node
                result.append(node)
            if is_leaf:
                node["candidate"] = candidate
                node["is_dir"] = candidate["is_dir"]
                node["size_bytes"] = None if candidate["is_dir"] else candidate["size_bytes"]
                node["previous_scan"] = candidate.get("previous_scan", False)
            parent_path = relative_path
    return result


def merge_recovery_candidates(previous_candidates, current_candidates):
    """Keep earlier un-restored results while preferring fresh records for matching paths."""
    merged = {}
    for candidate in previous_candidates:
        item = dict(candidate)
        item["previous_scan"] = True
        merged[ntpath.normcase(item["relative_path"])] = item
    for candidate in current_candidates:
        item = dict(candidate)
        item.pop("previous_scan", None)
        merged[ntpath.normcase(item["relative_path"])] = item
    return list(merged.values())


def _available_physical_memory() -> int:
    class MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("dwLength", wintypes.DWORD),
            ("dwMemoryLoad", wintypes.DWORD),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    memory = MemoryStatus()
    memory.dwLength = ctypes.sizeof(memory)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GlobalMemoryStatusEx.argtypes = (ctypes.POINTER(MemoryStatus),)
    kernel32.GlobalMemoryStatusEx.restype = wintypes.BOOL
    if not kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)):
        raise ctypes.WinError(ctypes.get_last_error())
    return memory.ullAvailPhys


def _image_integrity_issue(filename: str, stream) -> Optional[str]:
    if ntpath.splitext(filename)[1].casefold() not in {
        ".bmp", ".gif", ".ico", ".jpeg", ".jpg", ".png", ".tif", ".tiff", ".webp"
    }:
        return None

    from PIL import Image

    try:
        stream.seek(0)
        with Image.open(stream) as image:
            frame_count = getattr(image, "n_frames", 1)
            image.verify()
        stream.seek(0)
        with Image.open(stream) as image:
            for frame_number in range(frame_count):
                image.seek(frame_number)
                image.load()
    except (OSError, EOFError, SyntaxError, ValueError) as error:
        return str(error)
    finally:
        stream.seek(0)
    return None


def _relative_path_contains(parent: str, child: str) -> bool:
    parent = ntpath.normcase(parent.rstrip("\\"))
    child = ntpath.normcase(child.rstrip("\\"))
    return not parent or child == parent or child.startswith(parent + "\\")


def recover_selected_ntfs_items(
    source: str,
    selected_items,
    candidates,
    destination_folder: str,
    on_progress: Optional[Callable[[int, str], None]] = None,
):
    """Recover selected deleted NTFS records into a new folder on the source volume."""
    source_letter = _validate_source_volume(source)
    folder_drive, _ = ntpath.splitdrive(destination_folder)
    try:
        folder_letter = normalize_drive_letter(folder_drive)
    except ValueError as error:
        raise RecoveryError("Choose a restore folder on the source volume.") from error
    if folder_letter != source_letter or not ntpath.isabs(destination_folder):
        raise RecoveryError("The restore folder must be an absolute path on the source volume.")
    if ntpath.normcase(ntpath.normpath(destination_folder)) == ntpath.normcase(source_letter + "\\"):
        raise RecoveryError("Choose a new restore folder below the source drive root.")

    selected_paths = []
    for item in selected_items:
        if not isinstance(item, dict) or not item.get("is_dir") and not item.get("candidate"):
            raise RecoveryError("A selected recovery item is invalid.")
        relative_path = str(item.get("relative_path", "")).strip("\\")
        if relative_path and any(part in (".", "..") for part in relative_path.split("\\")):
            raise RecoveryError("A selected recovery item has an invalid path.")
        selected_paths.append((relative_path, bool(item.get("is_dir"))))
    if not selected_paths:
        raise RecoveryError("Select at least one recovered file or folder.")

    selected_candidates = []
    for candidate in candidates:
        if any(
            (is_directory and _relative_path_contains(path, candidate["relative_path"]))
            or (not is_directory and ntpath.normcase(path) == ntpath.normcase(candidate["relative_path"]))
            for path, is_directory in selected_paths
        ):
            selected_candidates.append(candidate)
    if not selected_candidates:
        raise RecoveryError("The selected entries contain no recoverable NTFS records.")

    try:
        from dissect.ntfs.exceptions import Error as NtfsError
    except (ImportError, ValueError) as error:
        raise RecoveryError(
            "The built-in NTFS recovery engine requires Python 3.10 through 3.14 and the "
            "project requirements."
        ) from error

    files = [item for item in selected_candidates if not item["is_dir"]]
    total_bytes = sum(item["size_bytes"] for item in files)
    bytes_written = 0
    folders_created = 0
    restored_records = []
    integrity_issues = []
    if on_progress:
        on_progress(0, "Restoring selected files")
    destination_folder = os.path.abspath(destination_folder)
    try:
        with _open_ntfs_volume(source_letter) as filesystem:
            with ExitStack() as streams:
                prepared_items = []
                for candidate in selected_candidates:
                    target = os.path.abspath(
                        os.path.join(
                            destination_folder,
                            *candidate["relative_path"].split("\\"),
                        )
                    )
                    try:
                        common_path = os.path.commonpath((destination_folder, target))
                    except ValueError as error:
                        raise RecoveryError(
                            "A recovered item resolves outside the restore folder."
                        ) from error
                    if os.path.normcase(common_path) != os.path.normcase(destination_folder):
                        raise RecoveryError(
                            "A recovered item resolves outside the restore folder."
                        )
                    try:
                        record = filesystem.mft.get(candidate["record_number"])
                        if (
                            record.header.SequenceNumber != candidate["sequence_number"]
                            or record.header.Flags & 0x01
                        ):
                            raise RecoveryError(
                                f"The source record for {candidate['name']} changed after scanning."
                            )
                        stream = None if candidate["is_dir"] else streams.enter_context(record.open())
                        prepared_items.append((candidate, target, stream))
                    except RecoveryError:
                        raise
                    except (
                        OSError, NtfsError, EOFError, ValueError, struct.error, TypeError
                    ) as error:
                        raise RecoveryError(
                            f"Could not prepare {candidate['name']} for recovery: {error}"
                        ) from error

                temporary_root = tempfile.gettempdir()
                temporary_drive = ntpath.splitdrive(os.path.abspath(temporary_root))[0]
                use_memory_staging = (
                    not temporary_drive
                    or normalize_drive_letter(temporary_drive) == source_letter
                )
                if use_memory_staging and total_bytes > _available_physical_memory() * 0.3:
                    raise RecoveryError(
                        "There is not enough available memory to safely stage these files "
                        "before writing to the source drive. Restore fewer files at a time."
                    )

                staged_items = []
                temporary_directory = None
                if not use_memory_staging:
                    temporary_directory = streams.enter_context(
                        tempfile.TemporaryDirectory(
                            prefix="DiskinfoBT2_Restore_",
                            dir=temporary_root,
                        )
                    )

                staged_bytes = 0
                for index, (candidate, target, recovered_stream) in enumerate(prepared_items):
                    if candidate["is_dir"]:
                        staged_items.append((candidate, target, None))
                        continue

                    staged_path = None
                    staged_stream = None
                    if use_memory_staging:
                        staged_stream = io.BytesIO()
                        streams.callback(staged_stream.close)
                    else:
                        staged_path = os.path.join(temporary_directory, f"{index}.data")
                    try:
                        stage_context = (
                            nullcontext(staged_stream)
                            if use_memory_staging
                            else open(staged_path, "wb")
                        )
                        with stage_context as staged_output:
                            file_bytes = 0
                            while True:
                                chunk = recovered_stream.read(1024 * 1024)
                                if not chunk:
                                    break
                                staged_output.write(chunk)
                                file_bytes += len(chunk)
                                staged_bytes += len(chunk)
                                if on_progress and total_bytes:
                                    percent = min(49, int(staged_bytes * 50 / total_bytes))
                                    on_progress(percent, "Staging source data before restore")
                        if file_bytes != candidate["size_bytes"]:
                            raise RecoveryError(
                                f"Could not stage all data for {candidate['name']}: "
                                f"read {file_bytes} of {candidate['size_bytes']} bytes."
                            )
                    except RecoveryError:
                        raise
                    except (OSError, EOFError, ValueError, TypeError) as error:
                        raise RecoveryError(
                            f"Could not stage {candidate['name']} before restoring: {error}"
                        ) from error

                    image_stream = (
                        staged_stream
                        if use_memory_staging
                        else open(staged_path, "rb")
                    )
                    try:
                        issue = _image_integrity_issue(candidate["name"], image_stream)
                    finally:
                        if not use_memory_staging:
                            image_stream.close()
                    if issue:
                        integrity_issues.append(
                            {"name": candidate["name"], "message": issue}
                        )

                    if staged_stream is not None:
                        staged_stream.seek(0)
                    staged_items.append(
                        (candidate, target, staged_stream if use_memory_staging else staged_path)
                    )

                try:
                    os.makedirs(destination_folder, exist_ok=False)
                except OSError as error:
                    raise RecoveryError(
                        f"Could not create restore folder {destination_folder}: {error}"
                    ) from error

                for candidate, target, staged_content in staged_items:
                    try:
                        if candidate["is_dir"]:
                            os.makedirs(target, exist_ok=True)
                            folders_created += 1
                            restored_records.append(
                                (candidate["record_number"], candidate["sequence_number"])
                            )
                            continue
                        os.makedirs(os.path.dirname(target), exist_ok=True)
                        stage_context = (
                            nullcontext(staged_content)
                            if use_memory_staging
                            else open(staged_content, "rb")
                        )
                        with stage_context as staged_input, open(target, "wb") as output:
                            while True:
                                chunk = staged_input.read(1024 * 1024)
                                if not chunk:
                                    break
                                output.write(chunk)
                                bytes_written += len(chunk)
                                if on_progress and total_bytes:
                                    percent = 50 + min(
                                        49, int(bytes_written * 50 / total_bytes)
                                    )
                                    on_progress(percent, "Writing restored files")
                        if os.path.getsize(target) != candidate["size_bytes"]:
                            raise RecoveryError(
                                f"Recovered data for {candidate['name']} was incomplete. "
                                f"Partial output remains at {target}."
                            )
                        restored_records.append(
                            (candidate["record_number"], candidate["sequence_number"])
                        )
                    except RecoveryError:
                        raise
                    except (
                        OSError, NtfsError, EOFError, ValueError, struct.error, TypeError
                    ) as error:
                        raise RecoveryError(
                            f"Could not recover {candidate['name']}. Partial output, if any, "
                            f"remains in {destination_folder}: {error}"
                        ) from error
    except RecoveryError:
        raise
    except (
        OSError, NtfsError, EOFError, ValueError, struct.error, TypeError
    ) as error:
        raise RecoveryError(
            f"Could not restore selected items. Partial output, if any, "
            f"remains in {destination_folder}: {error}"
        ) from error
    if on_progress:
        on_progress(100, "Restore complete")
    return {
        "destination": destination_folder,
        "files_restored": len(files),
        "folders_created": folders_created,
        "bytes_restored": bytes_written,
        "restored_records": restored_records,
        "integrity_issues": integrity_issues,
    }
