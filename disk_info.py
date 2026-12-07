"""
DiskinfoBT2 - Disk Information Collector
Collects comprehensive disk data from Windows using PowerShell/WMI,
including S.M.A.R.T. attributes, partitions, and volume information.

Supports two collection paths:
  1. Storage cmdlets (Get-PhysicalDisk) — full data, requires Admin
  2. WMI fallback (Win32_DiskDrive) — basic data, no Admin required
"""

import subprocess
import json
import os
import re
import shutil
import sys
from typing import List, Dict, Optional, Any


# ── Known Brands ──────────────────────────────────────────────────────────────

KNOWN_BRANDS = [
    "Samsung", "Western Digital", "WDC", "WD", "Seagate", "Toshiba",
    "Kingston", "Crucial", "Intel", "SanDisk", "Micron", "HGST", "Hitachi",
    "SK hynix", "ADATA", "PNY", "Transcend", "Corsair", "Plextor", "OCZ",
    "Patriot", "Team", "Lexar", "Silicon Power", "Apacer", "Gigabyte",
    "HP", "Hewlett", "Maxtor", "Fujitsu", "LaCie", "Verbatim",
    "KIOXIA", "Phison", "Realtek", "JMicron", "Marvell", "Apple",
    "LITEON", "LITE-ON", "SPCC", "KingSpec", "Netac", "Colorful",
    "Hikvision", "Aigo", "Lenovo", "Dell", "KingFast", "Acer",
    "Intenso", "Vaseky", "BIWIN", "FORESEE", "Ramsta", "GALAX",
    "Sabrent", "Mushkin", "KingDian", "Dogfish",
]

BRAND_NORMALIZE = {
    "WDC": "Western Digital", "WD": "Western Digital",
    "LITE-ON": "LITEON", "LITEON": "LITEON",
    "Hewlett": "HP",
}


# ── Fast In-Memory Caches ─────────────────────────────────────────────────────
_SYSTEM_DISK_CACHE: Dict[str, bool] = {}
_SYSTEM_DRIVE_CACHE: Dict[str, bool] = {}


# ── Helpers ───────────────────────────────────────────────────────────────────

def _run_powershell(command: str, timeout: int = 30) -> str:
    """Execute a PowerShell command and return stdout."""
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True, text=True, timeout=timeout,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return result.stdout.strip()
    except Exception:
        return ""


def extract_brand(model_name: str) -> str:
    """Extract the manufacturer brand from a disk model name."""
    if not model_name:
        return "Unknown"
    upper = model_name.upper()
    for brand in KNOWN_BRANDS:
        if brand.upper() in upper:
            return BRAND_NORMALIZE.get(brand, brand)
    parts = model_name.strip().split()
    return parts[0] if parts else "Unknown"


def format_size(size_bytes) -> str:
    """Format bytes to a human-readable string."""
    try:
        size = float(size_bytes)
    except (TypeError, ValueError):
        return "N/A"
    if size <= 0:
        return "N/A"
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if size < 1024:
            return f"{size:.1f} {unit}" if unit in ("GB", "TB", "PB") else f"{size:.0f} {unit}"
        size /= 1024
    return f"{size:.1f} EB"


def _resolve_media_type(raw) -> str:
    """Resolve MediaType from PowerShell (int or string)."""
    mapping = {0: "Unspecified", 3: "HDD", 4: "SSD", 5: "SCM"}
    if isinstance(raw, int):
        return mapping.get(raw, str(raw))
    s = str(raw).strip()
    if s in ("HDD", "SSD", "SCM", "Unspecified"):
        return s
    try:
        return mapping.get(int(s), s)
    except ValueError:
        return s if s else "Unknown"


def _resolve_bus_type(raw) -> str:
    """Resolve BusType from PowerShell (int or string)."""
    mapping = {
        0: "Unknown", 1: "SCSI", 2: "ATAPI", 3: "ATA", 4: "IEEE 1394",
        5: "SSA", 6: "Fibre Channel", 7: "USB", 8: "RAID", 9: "iSCSI",
        10: "SAS", 11: "SATA", 12: "SD", 13: "MMC", 17: "NVMe",
    }
    if isinstance(raw, int):
        return mapping.get(raw, str(raw))
    s = str(raw).strip()
    if s in mapping.values():
        return s
    try:
        return mapping.get(int(s), s)
    except ValueError:
        return s if s else "Unknown"


def _safe_int(val, default=None):
    """Safely convert to int."""
    if val is None:
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _smart_issue_score(smart_attributes) -> Optional[int]:
    """Estimate condition from SMART sector counts when no wear metric exists."""
    weights = {5: 6, 197: 15, 198: 20}
    penalty = 0
    has_issue = False
    for attribute_id, weight in weights.items():
        count = (smart_attributes or {}).get(attribute_id, {}).get("raw16", 0)
        if isinstance(count, bool) or not isinstance(count, (int, float)):
            continue
        count = max(0, int(count))
        if count:
            has_issue = True
            penalty += count * weight
    return max(0, 100 - penalty) if has_issue else None


def _health_percentage(
    wear, health_status, smart_verified=False, smart_attributes=None
) -> Optional[int]:
    """Return measured remaining wear or an explicitly estimated condition score."""
    status = str(health_status or "").strip().lower()
    if status in {
        "unhealthy", "critical", "failed", "failure",
        "pred fail", "predicted failure", "error",
    }:
        return 0
    if isinstance(wear, (int, float)) and not isinstance(wear, bool) and wear > 0:
        return max(0, min(100, 100 - int(wear)))
    issue_score = _smart_issue_score(smart_attributes)
    if issue_score is not None:
        return issue_score
    if status in {"warning", "degraded", "caution"}:
        return 50
    if smart_verified and status in {"healthy", "ok", "0"}:
        return 100
    return None


def _health_percentage_source(
    wear, health_status, smart_verified, smartctl_pct=None, smart_attributes=None
):
    if smartctl_pct is not None:
        return "SMART endurance"
    status = str(health_status or "").strip().lower()
    if status in {
        "unhealthy", "critical", "failed", "failure",
        "pred fail", "predicted failure", "error",
    }:
        return "Status-derived estimate"
    if isinstance(wear, (int, float)) and not isinstance(wear, bool) and wear > 0:
        return "Windows wear counter"
    if _smart_issue_score(smart_attributes) is not None:
        return "SMART issue estimate"
    if _health_percentage(None, health_status, smart_verified) is not None:
        return "Status-derived estimate"
    return "Unavailable"


def _health_status_label(health_status, health_pct) -> str:
    """Return a concise status without treating Windows' status as SMART health."""
    status = str(health_status or "Unknown").strip()
    if health_pct is None and status.lower() in {"healthy", "ok", "0"}:
        return "Unavailable"
    return status


def _parse_smart_attributes(vendor_specific) -> Dict[int, Dict[str, int]]:
    """Parse ATA SMART attribute records from the Windows WMI byte array."""
    if not isinstance(vendor_specific, (list, tuple, bytes, bytearray)):
        return {}
    try:
        data = bytes(int(value) for value in vendor_specific)
    except (TypeError, ValueError, OverflowError):
        return {}
    if len(data) < 362:
        return {}

    attributes = {}
    for offset in range(2, min(len(data), 362) - 11, 12):
        attribute_id = data[offset]
        if attribute_id == 0:
            continue
        attributes[attribute_id] = {
            "current": data[offset + 3],
            "worst": data[offset + 4],
            "raw": int.from_bytes(data[offset + 5:offset + 11], "little"),
            "raw16": int.from_bytes(data[offset + 5:offset + 7], "little"),
        }
    return attributes


def _normalize_smart_instance(value) -> str:
    """Normalize WMI SMART instance suffixes for exact PNP-device matching."""
    return re.sub(r"_\d+$", "", str(value or "").strip()).casefold()


def _find_smart_record(pnp_device_id, records):
    target = _normalize_smart_instance(pnp_device_id)
    if not target:
        return None
    matches = [
        record for record in records
        if _normalize_smart_instance(record.get("InstanceName")) == target
    ]
    return matches[0] if len(matches) == 1 else None


def _smart_health_for_device(pnp_device_id, status_records, data_records):
    """Return SMART condition and critical sector counts when WMI exposes them."""
    data_record = _find_smart_record(pnp_device_id, data_records)
    status_record = _find_smart_record(pnp_device_id, status_records)
    attributes = _parse_smart_attributes(
        data_record.get("VendorSpecific") if data_record else None
    )
    if not attributes and not status_record:
        return None

    predicts_failure = status_record and str(
        status_record.get("PredictFailure", "")
    ).strip().lower() in {"true", "1"}
    if predicts_failure:
        return {
            "status": "Unhealthy",
            "details": "SMART predicts drive failure",
            "attributes": attributes,
            "temperature": _smart_temperature(attributes),
        }

    issues = []
    for attribute_id, label in (
        (5, "reallocated sectors"),
        (197, "pending sectors"),
        (198, "uncorrectable sectors"),
    ):
        raw_value = attributes.get(attribute_id, {}).get("raw16", 0)
        if raw_value > 0:
            issues.append(f"{raw_value} {label}")

    if issues:
        return {
            "status": "Caution",
            "details": "SMART reports " + ", ".join(issues),
            "attributes": attributes,
            "temperature": _smart_temperature(attributes),
        }
    if attributes:
        return {
            "status": "Healthy",
            "details": "SMART attributes do not report critical sector errors",
            "attributes": attributes,
            "temperature": _smart_temperature(attributes),
        }
    if status_record:
        return {
            "status": "Healthy",
            "details": "SMART failure prediction is clear",
            "attributes": {},
            "temperature": None,
        }
    return None


def _smart_temperature(attributes) -> Optional[int]:
    """Read the current Celsius byte from common ATA temperature attributes."""
    for attribute_id in (194, 190):
        raw_value = attributes.get(attribute_id, {}).get("raw")
        if raw_value is not None:
            temperature = raw_value & 0xFF
            if 1 <= temperature <= 100:
                return temperature
    return None


def _find_smartctl() -> Optional[str]:
    """Find a bundled or installed smartctl executable."""
    app_dir = os.path.dirname(os.path.abspath(__file__))
    bundled_dirs = [
        os.path.join(app_dir, "tools"),
        os.path.join(getattr(sys, "_MEIPASS", app_dir), "tools"),
    ]
    for directory in bundled_dirs:
        candidate = os.path.join(directory, "smartctl.exe")
        if os.path.isfile(candidate):
            return candidate

    installed = shutil.which("smartctl.exe") or shutil.which("smartctl")
    if installed:
        return installed

    for program_files in (
        os.environ.get("ProgramW6432"),
        os.environ.get("ProgramFiles"),
        os.environ.get("ProgramFiles(x86)"),
    ):
        if program_files:
            candidate = os.path.join(
                program_files, "smartmontools", "bin", "smartctl.exe"
            )
            if os.path.isfile(candidate):
                return candidate
    return None


def _smartctl_windows_device_index(device_name) -> Optional[int]:
    """Map smartctl's Windows device aliases to PhysicalDrive indexes."""
    name = str(device_name or "").strip().lower()
    match = re.search(r"physicaldrive(\d+)$", name)
    if match:
        return int(match.group(1))

    match = re.search(r"/dev/sd([a-z]+)$", name)
    if match:
        index = 0
        for letter in match.group(1):
            index = index * 26 + ord(letter) - ord("a") + 1
        return index - 1

    match = re.search(r"/dev/nvme(\d+)(?:n\d+)?$", name)
    return int(match.group(1)) if match else None


def _run_smartctl_json(executable, arguments):
    try:
        result = subprocess.run(
            [executable] + arguments,
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (FileNotFoundError, PermissionError, subprocess.TimeoutExpired):
        return None
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _read_smartctl(device_id) -> Optional[Dict[str, Any]]:
    """Read SMART using the device type smartctl discovers for each Windows disk."""
    executable = _find_smartctl()
    if not executable:
        return None

    device_id = _safe_int(device_id)
    if device_id is None or device_id < 0:
        return None

    commands = []
    scan = _run_smartctl_json(executable, ["--scan-open", "-j"])
    for device in (scan or {}).get("devices", []):
        if not isinstance(device, dict):
            continue
        if _smartctl_windows_device_index(device.get("name")) != device_id:
            continue
        device_name = device.get("name")
        device_type = device.get("type")
        if device_name:
            command = ["-j", "-a"]
            if device_type:
                command += ["-d", str(device_type)]
            commands.append(command + [str(device_name)])

    physical_drive = rf"\\.\PhysicalDrive{device_id}"
    commands.extend((
        ["-j", "-a", physical_drive],
        ["-j", "-a", "-d", "sat", physical_drive],
    ))
    for command in commands:
        data = _run_smartctl_json(executable, command)
        if data and (
            data.get("temperature")
            or data.get("ata_smart_attributes")
            or data.get("smart_status")
            or data.get("endurance_used") is not None
            or data.get("nvme_smart_health_information_log")
        ):
            return data
    return None


def _smartctl_health(data) -> Optional[Dict[str, Any]]:
    """Normalize smartctl JSON health, temperature, and life data."""
    if not isinstance(data, dict):
        return None

    attributes = {}
    smart_attributes = data.get("ata_smart_attributes") or {}
    table = smart_attributes.get("table") or []
    for item in table:
        if not isinstance(item, dict):
            continue
        try:
            attribute_id = int(item.get("id"))
        except (TypeError, ValueError):
            continue
        raw = item.get("raw", {})
        raw_value = raw.get("value") if isinstance(raw, dict) else raw
        try:
            raw_value = int(raw_value or 0)
        except (TypeError, ValueError):
            raw_value = 0
        try:
            current = int(item.get("value") or 0)
            worst = int(item.get("worst") or 0)
        except (TypeError, ValueError):
            current = worst = 0
        attributes[attribute_id] = {
            "current": current,
            "worst": worst,
            "raw": raw_value,
            "raw16": raw_value & 0xFFFF,
        }

    smart_status = data.get("smart_status") or {}
    nvme_log = data.get("nvme_smart_health_information_log") or {}
    if smart_status.get("passed") is False:
        status = "Unhealthy"
        details = "SMART predicts drive failure"
    else:
        issues = [
            f"{attributes[attr_id]['raw16']} {label}"
            for attr_id, label in (
                (5, "reallocated sectors"),
                (197, "pending sectors"),
                (198, "uncorrectable sectors"),
            )
            if attributes.get(attr_id, {}).get("raw16", 0) > 0
        ]
        if issues:
            status = "Caution"
            details = "SMART reports " + ", ".join(issues)
        elif nvme_log.get("critical_warning"):
            status = "Caution"
            details = (
                "NVMe reports critical warning "
                + str(nvme_log["critical_warning"])
            )
        elif attributes or smart_status.get("passed") is True:
            status = "Healthy"
            details = (
                "SMART attributes do not report critical sector errors"
                if attributes else "SMART self-assessment reports healthy"
            )
        elif "critical_warning" in nvme_log:
            status = "Healthy"
            details = "NVMe reports no critical warnings"
        elif nvme_log or data.get("temperature"):
            status = "Unavailable"
            details = "SMART health status unavailable"
        else:
            return None

    temperature_data = data.get("temperature")
    temperature = (
        temperature_data.get("current")
        if isinstance(temperature_data, dict) else temperature_data
    )
    try:
        temperature = int(temperature)
    except (TypeError, ValueError):
        temperature = _smart_temperature(attributes)
    if temperature is not None and not 1 <= temperature <= 100:
        temperature = None

    endurance_used = data.get("endurance_used")
    if isinstance(endurance_used, dict):
        endurance_used = endurance_used.get("current_percent")
    if endurance_used is None:
        endurance_used = nvme_log.get("percentage_used")
    try:
        endurance_used = int(endurance_used)
    except (TypeError, ValueError):
        endurance_used = None
    health_pct = (
        max(0, min(100, 100 - endurance_used))
        if endurance_used is not None and endurance_used >= 0
        else None
    )

    return {
        "status": status,
        "details": details,
        "attributes": attributes,
        "temperature": temperature,
        "health_pct": health_pct,
        "model_name": data.get("model_name"),
    }


def _to_list(val) -> list:
    """Ensure a value is a list (handles single-dict JSON output)."""
    if val is None:
        return []
    if isinstance(val, dict):
        return [val]
    if isinstance(val, list):
        return val
    return []


# ── Primary Collection: Storage Cmdlets (Admin required) ──────────────────────

def _collect_storage_cmdlets() -> List[Dict[str, Any]]:
    """Use Get-PhysicalDisk + Get-StorageReliabilityCounter for full data."""
    ps = r"""
$ErrorActionPreference = 'SilentlyContinue'
$phys = @(Get-PhysicalDisk | Select-Object `
    DeviceId, FriendlyName, Model, SerialNumber, FirmwareVersion, `
    MediaType, BusType, HealthStatus, Size, `
    @{N='SizeGB';E={[math]::Round($_.Size/1GB,2)}}, `
    @{N='MediaTypeStr';E={$_.MediaType.ToString()}}, `
    @{N='BusTypeStr';E={$_.BusType.ToString()}}, `
    @{N='HealthStatusStr';E={$_.HealthStatus.ToString()}} `
)
$rel = @(Get-PhysicalDisk | Get-StorageReliabilityCounter | Select-Object `
    DeviceId, PowerOnHours, Temperature, Wear, `
    ReadErrorsTotal, WriteErrorsTotal `
)
$parts = @(Get-Partition | Select-Object `
    DiskNumber, PartitionNumber, DriveLetter, `
    @{N='SizeGB';E={[math]::Round($_.Size/1GB,2)}}, `
    Type, IsBoot, IsSystem `
)
$vols = @(Get-Volume | Where-Object {$_.DriveLetter} | Select-Object `
    DriveLetter, FileSystemLabel, FileSystem, `
    @{N='SizeGB';E={[math]::Round($_.Size/1GB,2)}}, `
    @{N='SizeBytes';E={$_.Size}}, `
    @{N='FreeGB';E={[math]::Round($_.SizeRemaining/1GB,2)}}, `
    @{N='FreeBytes';E={$_.SizeRemaining}} `
)
$smartDisks = @(Get-CimInstance Win32_DiskDrive | Select-Object Index, PNPDeviceID)
$smartStatus = @(Get-CimInstance -Namespace root/wmi -ClassName MSStorageDriver_FailurePredictStatus | Select-Object InstanceName, PredictFailure, Reason)
$smartData = @(Get-CimInstance -Namespace root/wmi -ClassName MSStorageDriver_FailurePredictData | Select-Object InstanceName, VendorSpecific)
@{ P=$phys; R=$rel; T=$parts; V=$vols; D=$smartDisks; S=$smartStatus; A=$smartData } | ConvertTo-Json -Depth 4 -Compress
"""
    raw = _run_powershell(ps, timeout=45)
    if not raw:
        return []
    try:
        blob = json.loads(raw)
    except json.JSONDecodeError:
        return []

    phys_list = _to_list(blob.get("P"))
    if not phys_list:
        return []  # Storage cmdlets didn't work → caller falls back

    rel_list = _to_list(blob.get("R"))
    part_list = _to_list(blob.get("T"))
    vol_list = _to_list(blob.get("V"))
    smart_disk_map = {
        str(d["Index"]): d.get("PNPDeviceID")
        for d in _to_list(blob.get("D"))
        if d.get("Index") is not None
    }
    smart_status_list = _to_list(blob.get("S"))
    smart_data_list = _to_list(blob.get("A"))

    # Maps
    rel_map = {str(r["DeviceId"]): r for r in rel_list if r.get("DeviceId") is not None}

    part_map: Dict[str, list] = {}
    for p in part_list:
        part_map.setdefault(str(p.get("DiskNumber", "")), []).append(p)

    vol_map = {}
    for v in vol_list:
        dl = v.get("DriveLetter")
        if dl:
            vol_map[str(dl)] = v

    # Build disks
    disks = []
    for pd_item in phys_list:
        dev_id = str(pd_item.get("DeviceId", ""))
        rel = rel_map.get(dev_id, {})

        friendly = pd_item.get("FriendlyName") or pd_item.get("Model") or "Unknown Disk"
        model = pd_item.get("Model") or friendly
        brand = extract_brand(model)

        media_str = pd_item.get("MediaTypeStr") or pd_item.get("MediaType")
        storage_type = _resolve_media_type(media_str)
        bus_str = pd_item.get("BusTypeStr") or pd_item.get("BusType")
        bus_type = _resolve_bus_type(bus_str)

        # Health
        raw_health_status = pd_item.get("HealthStatusStr") or str(
            pd_item.get("HealthStatus", "Unknown")
        )
        wear = rel.get("Wear")
        smartctl_health = _smartctl_health(_read_smartctl(dev_id))
        if smartctl_health and smartctl_health.get("model_name"):
            model = str(smartctl_health["model_name"]).strip() or model
            brand = extract_brand(model)
        smart_health = smartctl_health or _smart_health_for_device(
            smart_disk_map.get(dev_id), smart_status_list, smart_data_list
        )
        effective_status = smart_health["status"] if smart_health else raw_health_status
        smartctl_pct = smartctl_health.get("health_pct") if smartctl_health else None
        health_pct = (
            smartctl_pct if smartctl_pct is not None
            else _health_percentage(
                wear,
                effective_status,
                smart_verified=smart_health is not None,
                smart_attributes=smart_health.get("attributes") if smart_health else None,
            )
        )
        health_pct_source = _health_percentage_source(
            wear,
            effective_status,
            smart_health is not None,
            smartctl_pct,
            smart_health.get("attributes") if smart_health else None,
        )
        health_str = (
            smart_health["status"] if smart_health
            else _health_status_label(raw_health_status, health_pct)
        )
        health_details = (
            smart_health["details"] if smart_health
            else (
                "Windows reports Healthy; SMART data unavailable"
                if health_str == "Unavailable" else ""
            )
        )
        if health_pct_source in ("Status-derived estimate", "SMART issue estimate"):
            estimate_note = (
                "SMART-count estimate (6/15/20 points per reallocated/pending/uncorrectable sector); not reported life"
                if health_pct_source == "SMART issue estimate"
                else "Estimated score from SMART/Windows condition; not reported drive life"
            )
            health_details = f"{health_details}; {estimate_note}" if health_details else estimate_note

        # Power on hours
        poh = _safe_int(rel.get("PowerOnHours"))
        if poh and poh > 0:
            days, hrs = divmod(poh, 24)
            poh_display = f"{poh:,} hrs ({days}d {hrs}h)"
        else:
            poh_display = "N/A"

        # Temperature
        temp = _safe_int(rel.get("Temperature"))
        if temp is None or temp <= 0:
            temp = (
                smart_health.get("temperature")
                if smart_health else None
            ) or _smart_temperature(smart_health["attributes"] if smart_health else {})
        temp_display = f"{temp}°C" if temp and temp > 0 else "N/A"

        # Capacity
        size_bytes = pd_item.get("Size", 0) or 0
        size_gb = pd_item.get("SizeGB", 0) or 0

        serial = (pd_item.get("SerialNumber") or "N/A").strip()
        firmware = (pd_item.get("FirmwareVersion") or "N/A").strip()

        # Volumes
        sys_letter = os.environ.get("SystemDrive", "C:")[0].upper()
        is_sys_disk = False
        volumes = []
        for pt in part_map.get(dev_id, []):
            dl = pt.get("DriveLetter")
            is_boot_part = bool(pt.get("IsBoot", False))
            is_sys_part = bool(pt.get("IsSystem", False))
            dl_upper = str(dl).strip().upper() if dl else ""
            is_c = (dl_upper == sys_letter)

            is_vol_sys = is_boot_part or is_sys_part or is_c
            if is_vol_sys:
                is_sys_disk = True

            if dl:
                _SYSTEM_DRIVE_CACHE[dl_upper] = is_vol_sys

            vi = vol_map.get(str(dl), {}) if dl else {}
            volumes.append({
                "partition_number": pt.get("PartitionNumber", ""),
                "drive_letter": f"{dl}:" if dl else "",
                "size_gb": pt.get("SizeGB", 0),
                "type": pt.get("Type") or "",
                "is_boot": is_boot_part,
                "is_system": is_sys_part,
                "is_system_volume": is_vol_sys,
                "label": vi.get("FileSystemLabel", "") or "",
                "file_system": vi.get("FileSystem", "") or "",
                "total_gb": vi.get("SizeGB", 0),
                "free_gb": vi.get("FreeGB", 0),
                "total_bytes": vi.get("SizeBytes", 0),
                "free_bytes": vi.get("FreeBytes", 0),
            })

        _SYSTEM_DISK_CACHE[dev_id] = is_sys_disk

        disks.append({
            "device_id": dev_id,
            "name": friendly,
            "model": model,
            "brand": brand,
            "serial": serial,
            "firmware": firmware,
            "capacity_bytes": size_bytes,
            "capacity_gb": size_gb,
            "capacity_display": format_size(size_bytes),
            "storage_type": storage_type,
            "bus_type": bus_type,
            "health_status": health_str,
            "health_pct": health_pct,
            "health_pct_source": health_pct_source,
            "health_details": health_details,
            "smart_attributes": smart_health["attributes"] if smart_health else {},
            "temperature": temp,
            "temperature_display": temp_display,
            "power_on_hours": poh,
            "power_on_display": poh_display,
            "wear": wear,
            "read_errors": rel.get("ReadErrorsTotal"),
            "write_errors": rel.get("WriteErrorsTotal"),
            "is_system_disk": is_sys_disk,
            "volumes": volumes,
        })

    disks.sort(key=lambda d: int(d["device_id"]) if d["device_id"].isdigit() else 999)
    return disks


# ── Fallback Collection: WMI (no Admin required for basic info) ───────────────

def _collect_wmi_fallback() -> List[Dict[str, Any]]:
    """Use Win32_DiskDrive for basic disk info when Storage cmdlets fail."""
    ps = r"""
$ErrorActionPreference = 'SilentlyContinue'
$disks = @(Get-CimInstance Win32_DiskDrive | Select-Object `
    Index, Model, SerialNumber, FirmwareRevision, InterfaceType, `
    MediaType, Size, Partitions, Status, Caption, PNPDeviceID, `
    @{N='SizeGB';E={[math]::Round($_.Size/1GB,2)}} `
)
$vols = @(Get-CimInstance Win32_LogicalDisk | Where-Object {$_.DriveType -eq 3} | Select-Object `
    DeviceID, VolumeName, FileSystem, `
    @{N='SizeGB';E={[math]::Round($_.Size/1GB,2)}}, `
    @{N='SizeBytes';E={$_.Size}}, `
    @{N='FreeGB';E={[math]::Round($_.FreeSpace/1GB,2)}}, `
    @{N='FreeBytes';E={$_.FreeSpace}} `
)
$smartStatus = @(Get-CimInstance -Namespace root/wmi -ClassName MSStorageDriver_FailurePredictStatus | Select-Object InstanceName, PredictFailure, Reason)
$smartData = @(Get-CimInstance -Namespace root/wmi -ClassName MSStorageDriver_FailurePredictData | Select-Object InstanceName, VendorSpecific)
@{ D=$disks; V=$vols; S=$smartStatus; A=$smartData } | ConvertTo-Json -Depth 4 -Compress
"""
    raw = _run_powershell(ps, timeout=45)
    if not raw:
        return []
    try:
        blob = json.loads(raw)
    except json.JSONDecodeError:
        return []

    wmi_list = _to_list(blob.get("D"))
    vol_list = _to_list(blob.get("V"))
    smart_status_list = _to_list(blob.get("S"))
    smart_data_list = _to_list(blob.get("A"))
    if not wmi_list:
        return []

    disks = []
    for w in wmi_list:
        idx = str(w.get("Index", "0"))
        model = w.get("Model", "") or w.get("Caption", "") or "Unknown Disk"
        brand = extract_brand(model)

        iface = str(w.get("InterfaceType", "") or "")
        media_raw = str(w.get("MediaType", "") or "")

        # Detect storage type
        storage = "HDD"
        if "ssd" in model.lower() or "nvme" in model.lower():
            storage = "SSD"
        elif "removable" in media_raw.lower():
            storage = "Removable"

        # Detect bus type
        bus = iface if iface else "Unknown"
        if "usb" in iface.lower():
            bus = "USB"
        elif "nvme" in model.lower():
            bus = "NVMe"
            storage = "SSD"
        elif iface.upper() in ("SCSI", "IDE"):
            bus = "SATA"

        serial = (w.get("SerialNumber") or "N/A").strip()
        firmware = (w.get("FirmwareRevision") or "N/A").strip()
        size_bytes = w.get("Size", 0) or 0
        size_gb = w.get("SizeGB", 0) or 0
        status = w.get("Status", "Unknown")

        smartctl_health = _smartctl_health(_read_smartctl(idx))
        if smartctl_health and smartctl_health.get("model_name"):
            model = str(smartctl_health["model_name"]).strip() or model
            brand = extract_brand(model)
        smart_health = smartctl_health or _smart_health_for_device(
            w.get("PNPDeviceID"), smart_status_list, smart_data_list
        )
        effective_status = smart_health["status"] if smart_health else status
        smartctl_pct = smartctl_health.get("health_pct") if smartctl_health else None
        health_pct = (
            smartctl_pct if smartctl_pct is not None
            else _health_percentage(
                None,
                effective_status,
                smart_verified=smart_health is not None,
                smart_attributes=smart_health.get("attributes") if smart_health else None,
            )
        )
        health_pct_source = _health_percentage_source(
            None,
            effective_status,
            smart_health is not None,
            smartctl_pct,
            smart_health.get("attributes") if smart_health else None,
        )
        health_str = (
            smart_health["status"] if smart_health
            else _health_status_label(status, health_pct)
        )
        health_details = (
            smart_health["details"] if smart_health
            else (
                "Windows reports Healthy; SMART data unavailable"
                if health_str == "Unavailable" else ""
            )
        )
        if health_pct_source in ("Status-derived estimate", "SMART issue estimate"):
            estimate_note = (
                "SMART-count estimate (6/15/20 points per reallocated/pending/uncorrectable sector); not reported life"
                if health_pct_source == "SMART issue estimate"
                else "Estimated score from SMART/Windows condition; not reported drive life"
            )
            health_details = f"{health_details}; {estimate_note}" if health_details else estimate_note

        temp = (
            smart_health.get("temperature")
            if smart_health else None
        ) or _smart_temperature(smart_health["attributes"] if smart_health else {})
        temp_display = f"{temp}°C" if temp is not None else "N/A (SMART temperature unavailable)"

        is_sys_disk = (idx == "0")
        _SYSTEM_DISK_CACHE[idx] = is_sys_disk

        disks.append({
            "device_id": idx,
            "name": model,
            "model": model,
            "brand": brand,
            "serial": serial,
            "firmware": firmware,
            "capacity_bytes": size_bytes,
            "capacity_gb": size_gb,
            "capacity_display": format_size(size_bytes),
            "storage_type": storage,
            "bus_type": bus,
            "health_status": health_str,
            "health_pct": health_pct,
            "health_pct_source": health_pct_source,
            "health_details": health_details,
            "smart_attributes": smart_health["attributes"] if smart_health else {},
            "temperature": temp,
            "temperature_display": temp_display,
            "power_on_hours": None,
            "power_on_display": "N/A (requires Admin)",
            "wear": None,
            "read_errors": None,
            "write_errors": None,
            "is_system_disk": is_sys_disk,
            "volumes": [],  # WMI fallback doesn't map volumes to disks
        })

    disks.sort(key=lambda d: int(d["device_id"]) if d["device_id"].isdigit() else 999)
    return disks


# ── Public API ────────────────────────────────────────────────────────────────

def collect_all_disk_data() -> List[Dict[str, Any]]:
    """
    Collect comprehensive data for all physical disks.
    Tries Storage cmdlets first (Admin), falls back to WMI.
    """
    # Try the full-featured path first
    disks = _collect_storage_cmdlets()
    if disks:
        return disks

    # Fallback to WMI
    disks = _collect_wmi_fallback()
    return disks


def is_system_drive(drive_letter: str, live_check: bool = False) -> bool:
    """
    Check if the given drive letter belongs to the Windows system, boot, or OS drive.
    Returns True if it is a protected system drive (e.g. C:).
    Fast in-memory check (0 ms) by default.
    """
    if not drive_letter:
        return True
    letter = drive_letter.strip().rstrip(":\\/ ").upper()
    if len(letter) != 1 or not letter.isalpha():
        return True

    # 1. In-memory cache check
    if not live_check and letter in _SYSTEM_DRIVE_CACHE:
        return _SYSTEM_DRIVE_CACHE[letter]

    # 2. Standard Windows environment drives
    sys_drives = {
        os.environ.get("SystemDrive", "C:")[0].upper(),
        os.environ.get("SystemRoot", "C:")[0].upper(),
        os.environ.get("WINDIR", "C:")[0].upper(),
        "C",
    }
    if letter in sys_drives:
        _SYSTEM_DRIVE_CACHE[letter] = True
        return True

    if not live_check:
        return False

    # 3. Live check (only used during destructive format confirmation)
    ps = f"""
    $ErrorActionPreference = 'SilentlyContinue'
    $part = Get-Partition -DriveLetter '{letter}' | Select-Object -First 1 IsBoot, IsSystem
    if ($part) {{
        Write-Output "$($part.IsBoot),$($part.IsSystem)"
    }}
    """
    out = _run_powershell(ps, timeout=8).strip()
    if out:
        parts = [p.strip().lower() for p in out.split(",")]
        if "true" in parts:
            _SYSTEM_DRIVE_CACHE[letter] = True
            return True

    _SYSTEM_DRIVE_CACHE[letter] = False
    return False


def is_system_disk(disk_id: Any, live_check: bool = False) -> bool:
    """
    Check if a physical disk contains the Windows operating system,
    boot partition, system partition, or Windows system drive (C:).
    Returns True if it is a protected system disk.
    Fast in-memory lookup by default (0 ms, zero lag).
    """
    if disk_id is None:
        return True
    d_str = str(disk_id).strip()
    if not d_str.isdigit():
        return True

    # 1. Fast cache check
    if not live_check and d_str in _SYSTEM_DISK_CACHE:
        return _SYSTEM_DISK_CACHE[d_str]

    if not live_check:
        return True if d_str == "0" else False

    # 2. Live PowerShell check (only executed inside format execution thread)
    disk_num = int(d_str)
    is_sys = _run_powershell(f"(Get-Disk -Number {disk_num}).IsSystem").strip().lower()
    if is_sys == "true":
        _SYSTEM_DISK_CACHE[d_str] = True
        return True
    is_boot = _run_powershell(f"(Get-Disk -Number {disk_num}).IsBoot").strip().lower()
    if is_boot == "true":
        _SYSTEM_DISK_CACHE[d_str] = True
        return True

    sys_letter = os.environ.get("SystemDrive", "C:")[0].upper()
    sys_char = ord(sys_letter)
    contains_sys = _run_powershell(
        f"(Get-Partition -DiskNumber {disk_num}).DriveLetter -contains [char]{sys_char}"
    ).strip().lower()
    if contains_sys == "true":
        _SYSTEM_DISK_CACHE[d_str] = True
        return True

    has_boot_part = _run_powershell(
        f"@((Get-Partition -DiskNumber {disk_num}) | Where-Object {{ $_.IsBoot -or $_.IsSystem }}).Count"
    ).strip()
    if has_boot_part.isdigit() and int(has_boot_part) > 0:
        _SYSTEM_DISK_CACHE[d_str] = True
        return True

    _SYSTEM_DISK_CACHE[d_str] = False
    return False


def clean_and_format_disk(
    disk_id: Any,
    partition_style: str = "GPT",
    file_system: str = "NTFS",
    label: str = "",
    quick: bool = True,
) -> Dict[str, Any]:
    """
    Clean all partitions from a physical disk, re-initialize it,
    create a single primary partition using 100% of available space,
    and format it as a brand new drive (like brand new out-of-the-box).

    CRITICAL: Refuses to operate on system or boot disks.
    Requires Administrator privileges.

    Args:
        disk_id: Physical disk number/ID (e.g. 1 or '1')
        partition_style: 'GPT' (recommended) or 'MBR'
        file_system: 'NTFS', 'exFAT', or 'FAT32'
        label: Desired volume label (optional)
        quick: True for Quick Format, False for Full Format

    Returns:
        dict containing 'success', 'message', 'error', 'disk_id', 'drive_letter'
    """
    if disk_id is None:
        return {"success": False, "error": "No disk ID specified."}
    d_str = str(disk_id).strip()
    if not d_str.isdigit():
        return {"success": False, "error": f"Invalid disk ID: '{disk_id}'."}
    disk_num = int(d_str)

    # CRITICAL SYSTEM GUARD
    if is_system_disk(disk_num):
        return {
            "success": False,
            "error": f"Disk {disk_num} contains the Windows operating system and boot files. Wiping or formatting this disk is strictly blocked to prevent system destruction.",
            "disk_id": disk_num,
        }

    # Validate partition style
    pstyle = "GPT" if str(partition_style).strip().upper() == "GPT" else "MBR"

    # Validate file system
    valid_fs = {
        "NTFS": "NTFS",
        "FAT32": "FAT32",
        "EXFAT": "exFAT",
    }
    fs_key = str(file_system).strip().upper()
    if fs_key not in valid_fs:
        return {
            "success": False,
            "error": f"Unsupported file system '{file_system}'. Supported formats: NTFS, exFAT, FAT32.",
            "disk_id": disk_num,
        }
    fs = valid_fs[fs_key]
    clean_label = sanitize_volume_label(label, fs)

    # Build PowerShell script
    quick_val = "$true" if quick else "$false"
    ps_script = f"""
$ErrorActionPreference = 'Stop'
$diskNum = {disk_num}
$pStyle = '{pstyle}'
$fs = '{fs}'
$label = '{clean_label}'
$isQuick = {quick_val}

# Guard check
$d = Get-Disk -Number $diskNum
if (-not $d) {{ throw "Disk $diskNum does not exist." }}
if ($d.IsSystem -or $d.IsBoot) {{ throw "Disk $diskNum is a system disk and cannot be wiped." }}

# Release any active file locks
try {{
    Set-Disk -Number $diskNum -IsOffline $true -ErrorAction SilentlyContinue
    Start-Sleep -Milliseconds 400
    Set-Disk -Number $diskNum -IsOffline $false -ErrorAction SilentlyContinue
    Set-Disk -Number $diskNum -IsReadOnly $false -ErrorAction SilentlyContinue
}} catch {{}}

# Wipe all existing partitions
Clear-Disk -Number $diskNum -RemoveData -RemoveOEM -Confirm:$false

# Initialize disk
Initialize-Disk -Number $diskNum -PartitionStyle $pStyle

# Create 1 partition with maximum space
$part = New-Partition -DiskNumber $diskNum -UseMaximumSize -AssignDriveLetter
Start-Sleep -Milliseconds 600

$letter = $part.DriveLetter
if (-not $letter) {{
    $refreshed = Get-Partition -DiskNumber $diskNum | Where-Object {{ $_.Type -ne 'Reserved' }} | Select-Object -First 1
    if ($refreshed) {{
        $refreshed | Add-PartitionAccessPath -AssignDriveLetter -ErrorAction SilentlyContinue
        $letter = (Get-Partition -DiskNumber $diskNum | Where-Object {{ $_.Type -ne 'Reserved' }} | Select-Object -First 1).DriveLetter
    }}
}}

# Format newly created partition
if ($letter) {{
    $fmt = @{{
        DriveLetter = [char]$letter
        FileSystem = $fs
        Force = $true
        Full = -not $isQuick
    }}
    if ($label) {{
        $fmt['NewFileSystemLabel'] = $label
    }}
    try {{
        Format-Volume @fmt | Out-Null
    }} catch {{
        $q = if ($isQuick) {{ "/Q" }} else {{ "" }}
        $v = if ($label) {{ "/V:$label" }} else {{ "/V:" }}
        cmd.exe /c "format $($letter): /FS:$fs $v $q /X /Y"
    }}
    Write-Output "OK:$letter"
}} else {{
    if ($label) {{
        Format-Volume -Partition $part -FileSystem $fs -NewFileSystemLabel $label -Force -Full:(-not $isQuick) | Out-Null
    }} else {{
        Format-Volume -Partition $part -FileSystem $fs -Force -Full:(-not $isQuick) | Out-Null
    }}
    Write-Output "OK:None"
}}
"""

    timeout = 300 if quick else 7200
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )

        stdout = res.stdout.strip()
        stderr = res.stderr.strip()

        if res.returncode == 0 and "OK:" in stdout:
            letter_assigned = ""
            for line in stdout.splitlines():
                if line.startswith("OK:"):
                    letter_assigned = line.split(":", 1)[1].strip()
                    break

            dl_display = f"{letter_assigned}:" if letter_assigned and letter_assigned != "None" else "New Volume"
            return {
                "success": True,
                "message": f"Disk {disk_num} was completely cleaned, reinitialized as {pstyle}, and formatted as a single fresh {fs} volume ({dl_display}).",
                "disk_id": disk_num,
                "partition_style": pstyle,
                "file_system": fs,
                "drive_letter": dl_display,
                "label": clean_label,
            }

        # Handle failure
        err_msg = stderr or stdout or f"Command failed with code {res.returncode}"
        if "Access is denied" in err_msg or "privilege" in err_msg.lower():
            err_msg = "Access is denied. Administrator privileges are required to clean and format this disk."

        return {
            "success": False,
            "error": err_msg,
            "disk_id": disk_num,
        }

    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "error": f"Operation timed out after {timeout} seconds.",
            "disk_id": disk_num,
        }
    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error during disk formatting: {str(e)}",
            "disk_id": disk_num,
        }


def sanitize_volume_label(label: str, file_system: str = "NTFS") -> str:
    """
    Sanitize and truncate volume label according to file system rules.
    Disallows: * ? / \\ | . , ; : + = [ ] < > " &
    Length limits: FAT32 = 11 chars, NTFS/exFAT = 32 chars.
    """
    if not label:
        return ""
    # Strip illegal volume label characters
    clean = re.sub(r'[\*\?\/\\\|\.,;:\+=\[\]<>"&]', '', label.strip())
    fs = file_system.upper()
    if fs == "FAT32":
        clean = clean[:11]
    else:
        clean = clean[:32]
    return clean


def format_volume(
    drive_letter: str,
    file_system: str = "NTFS",
    label: str = "",
    quick: bool = True,
    cluster_size: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Format a volume in Windows.
    Safely rejects system / boot volumes.
    Uses native Windows formatting with dismount (/X) and forced confirmation (/Y).

    Args:
        drive_letter: Drive letter, e.g. 'E' or 'E:'
        file_system: 'NTFS', 'FAT32', 'exFAT', or 'ReFS'
        label: Desired volume label (optional)
        quick: True for Quick Format, False for Full Format
        cluster_size: Optional allocation unit size (e.g. 4096, 8192, '16K', etc.)

    Returns:
        dict containing 'success', 'message', 'error', 'drive_letter', 'file_system', 'label'
    """
    if not drive_letter:
        return {"success": False, "error": "No drive letter specified."}

    letter = drive_letter.strip().rstrip(":\\/ ").upper()
    if len(letter) != 1 or not letter.isalpha():
        return {"success": False, "error": f"Invalid drive letter: '{drive_letter}'."}

    # CRITICAL: Prevent formatting system drive
    if is_system_drive(letter):
        return {
            "success": False,
            "error": f"Drive {letter}: is the Windows system/boot drive. Formatting is strictly blocked to protect the operating system.",
            "drive_letter": f"{letter}:",
        }

    # Validate file system
    valid_fs = {
        "NTFS": "NTFS",
        "FAT32": "FAT32",
        "EXFAT": "exFAT",
        "REFS": "ReFS",
    }
    fs_key = file_system.strip().upper()
    if fs_key not in valid_fs:
        return {
            "success": False,
            "error": f"Unsupported file system '{file_system}'. Supported formats: NTFS, FAT32, exFAT.",
            "drive_letter": f"{letter}:",
        }
    fs = valid_fs[fs_key]

    clean_label = sanitize_volume_label(label, fs)

    # Normalize cluster size if given
    cluster_arg = None
    if cluster_size:
        val_str = str(cluster_size).lower().replace("bytes", "").replace("byte", "").strip()
        if val_str.isdigit():
            cluster_arg = str(int(val_str))
        elif val_str.endswith("k") or val_str.endswith("kb"):
            num = val_str.replace("kb", "").replace("k", "").strip()
            if num.isdigit():
                cluster_arg = f"{num}K"

    # Build command line
    args = ["cmd.exe", "/c", "format", f"{letter}:", f"/FS:{fs}"]
    if clean_label:
        args.append(f"/V:{clean_label}")
    else:
        args.append("/V:")
    if quick:
        args.append("/Q")
    if cluster_arg:
        args.append(f"/A:{cluster_arg}")
    args.extend(["/X", "/Y"])

    try:
        timeout = 180 if quick else 3600
        res = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )

        stdout = res.stdout.strip()
        stderr = res.stderr.strip()

        if res.returncode == 0:
            return {
                "success": True,
                "message": f"Drive {letter}: successfully formatted as {fs}.",
                "drive_letter": f"{letter}:",
                "file_system": fs,
                "label": clean_label,
                "output": stdout,
            }

        # Error interpretation
        err_msg = stderr or stdout or f"Format exited with error code {res.returncode}"
        if "Access is denied" in err_msg or "privilege" in err_msg.lower():
            err_msg = "Access is denied. Administrator privileges are required to format this drive."
        elif "write protected" in err_msg.lower():
            err_msg = "The drive is write protected. Please unlock the drive and try again."
        elif "too large" in err_msg.lower() or "cannot format" in err_msg.lower():
            if fs == "FAT32":
                err_msg = "Volume is too large for FAT32 (Windows limits FAT32 to 32 GB). Please use NTFS or exFAT."

        return {
            "success": False,
            "error": err_msg,
            "drive_letter": f"{letter}:",
            "returncode": res.returncode,
        }

    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "error": f"Format operation timed out after {timeout} seconds.",
            "drive_letter": f"{letter}:",
        }
    except Exception as e:
        return {
            "success": False,
            "error": f"Unexpected error during format: {str(e)}",
            "drive_letter": f"{letter}:",
        }


if __name__ == "__main__":
    import pprint
    data = collect_all_disk_data()
    if not data:
        print("No disks detected. Run as Administrator for full data.")
    for d in data:
        pprint.pprint(d)
        print()
