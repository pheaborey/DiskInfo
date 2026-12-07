"""
DiskinfoBT2 - Terminal / CLI Viewer & Formatter
View real disk info directly inside the terminal with clean formatting,
or format drives with full safeguards.
"""

import sys
import argparse
from disk_info import (
    collect_all_disk_data,
    format_size,
    is_system_drive,
    is_system_disk,
    format_volume,
    clean_and_format_disk,
)


# ANSI Color Codes for terminal
RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
CYAN = "\033[36m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
RED = "\033[31m"
BLUE = "\033[34m"
MAGENTA = "\033[35m"
WHITE = "\033[97m"


def print_banner():
    banner = f"""
{CYAN}{BOLD}========================================================================{RESET}
{WHITE}{BOLD}   💠 DiskinfoBT2 — Terminal Disk Monitor{RESET}
{CYAN}{BOLD}========================================================================{RESET}
"""
    print(banner.strip())


def get_health_badge(pct, status=None):
    normalized_status = (status or "").lower()
    if normalized_status in ("unhealthy", "critical", "bad", "pred fail", "error"):
        label = f"{pct}% (Critical: {status})" if pct is not None else status
        return f"{RED}{BOLD}🔴 {label}{RESET}"
    if pct is not None and pct < 30:
        return f"{RED}{BOLD}🔴 {pct}% (Critical){RESET}"
    if normalized_status in ("caution", "warning", "degraded"):
        label = f"{pct}% (Caution)" if pct is not None else status
        return f"{YELLOW}{BOLD}🟡 {label}{RESET}"
    if pct is None:
        normalized_status = (status or "Unavailable").lower()
        if normalized_status == "healthy":
            return f"{GREEN}{BOLD}🟢 {status}{RESET}"
        return f"{DIM}{status or 'Unavailable'}{RESET}"
    if pct >= 80:
        return f"{GREEN}{BOLD}🟢 {pct}% (Good){RESET}"
    elif pct >= 50:
        return f"{YELLOW}{BOLD}🟡 {pct}% (Warning){RESET}"
    else:
        return f"{RED}{BOLD}🔴 {pct}% (Critical){RESET}"


def display_terminal_info():
    print_banner()
    print(f"\n{DIM}Scanning physical and USB storage devices...{RESET}\n")

    disks = collect_all_disk_data()

    if not disks:
        print(f"{YELLOW}⚠️  No disks returned or access restricted.{RESET}")
        print(f"{DIM}Note: For full S.M.A.R.T. metrics (health %, power on hours, temp), run terminal as Administrator.{RESET}\n")
        return

    print(f"{BOLD}Found {len(disks)} storage drive(s):{RESET}\n")

    for i, d in enumerate(disks, 1):
        dev_id = d.get("device_id", "?")
        model = d.get("model", "Unknown")
        brand = d.get("brand", "Unknown")
        capacity = d.get("capacity_display", "N/A")
        stype = d.get("storage_type", "Unknown")
        bus = d.get("bus_type", "Unknown")
        health = d.get("health_pct")
        health_status = d.get("health_status")
        temp = d.get("temperature_display", "N/A")
        poh = d.get("power_on_display", "N/A")
        serial = d.get("serial", "N/A")
        firmware = d.get("firmware", "N/A")
        volumes = d.get("volumes", [])

        # Header per disk
        print(f"{CYAN}{BOLD}[Disk {dev_id}] {model}{RESET}")
        print(f"  {DIM}Brand:{RESET} {WHITE}{brand}{RESET}   |   {DIM}Type:{RESET} {WHITE}{stype}{RESET}   |   {DIM}Interface:{RESET} {WHITE}{bus}{RESET}")
        print(f"  {DIM}Capacity:{RESET} {BOLD}{WHITE}{capacity}{RESET}   |   {DIM}Health:{RESET} {get_health_badge(health, health_status)}")
        if d.get("health_details"):
            print(f"  {DIM}SMART:{RESET} {d['health_details']}")
        print(f"  {DIM}Temperature:{RESET} {WHITE}{temp}{RESET}   |   {DIM}Power-On Time:{RESET} {WHITE}{poh}{RESET}")
        print(f"  {DIM}Serial:{RESET} {WHITE}{serial}{RESET}   |   {DIM}Firmware:{RESET} {WHITE}{firmware}{RESET}")

        if volumes:
            print(f"  {DIM}Volumes:{RESET}")
            for v in volumes:
                letter = v.get("drive_letter", "")
                if not letter:
                    continue
                label = v.get("label") or "No Label"
                fs = v.get("file_system") or "—"
                tot = v.get("total_gb", 0)
                free = v.get("free_gb", 0)
                used = max(0, tot - free) if tot else 0
                pct = (used / tot * 100) if tot else 0
                print(f"    • {GREEN}{letter}{RESET} [{label}] {fs} - {tot:.1f} GB total ({free:.1f} GB free, {pct:.0f}% used)")

        print(f"{DIM}{'-' * 72}{RESET}\n")


def format_drive_cli(drive_letter: str, file_system: str = "NTFS", label: str = "", quick: bool = True):
    """Interactive CLI workflow to format a drive volume with safeguards."""
    print_banner()
    letter = drive_letter.strip().rstrip(":\\/ ").upper()

    print(f"\n{RED}{BOLD}========================================================================{RESET}")
    print(f"{RED}{BOLD}   ⚠️  WARNING: FORMAT DRIVE {letter}: {RESET}")
    print(f"{RED}{BOLD}========================================================================{RESET}\n")

    if is_system_drive(letter):
        print(f"{RED}{BOLD}❌ ERROR: Drive {letter}: is the Windows system or boot drive.{RESET}")
        print(f"{RED}Formatting this drive is strictly prohibited to protect the operating system.{RESET}\n")
        return

    print(f"  {DIM}Target Drive:{RESET}  {WHITE}{BOLD}{letter}:{RESET}")
    print(f"  {DIM}File System:{RESET}   {WHITE}{file_system}{RESET}")
    print(f"  {DIM}Volume Label:{RESET}  {WHITE}{label or '(None)'}{RESET}")
    print(f"  {DIM}Format Type:{RESET}   {WHITE}{'Quick Format' if quick else 'Full Format'}{RESET}\n")

    print(f"{YELLOW}{BOLD}All existing files, data, and partitions on {letter}: will be PERMANENTLY ERASED.{RESET}")
    try:
        confirm = input(f"Are you sure you want to proceed? Type '{letter}' to confirm: ").strip()
    except (KeyboardInterrupt, EOFError):
        print(f"\n{YELLOW}Format aborted by user.{RESET}\n")
        return

    if confirm.upper() != letter:
        print(f"\n{YELLOW}Confirmation mismatch ('{confirm}' != '{letter}'). Format cancelled.{RESET}\n")
        return

    print(f"\n{CYAN}⚡ Formatting drive {letter}: as {file_system}... Please wait.{RESET}")
    result = format_volume(
        drive_letter=letter,
        file_system=file_system,
        label=label,
        quick=quick,
    )

    if result.get("success"):
        print(f"\n{GREEN}{BOLD}✅ SUCCESS: {result.get('message')}{RESET}\n")
    else:
        print(f"\n{RED}{BOLD}❌ FAILED: {result.get('error')}{RESET}\n")


def clean_disk_cli(disk_id: str, partition_style: str = "GPT", file_system: str = "NTFS", label: str = "New Volume", quick: bool = True):
    """Interactive CLI workflow to clean all partitions and reformat an entire physical disk."""
    print_banner()
    d_str = str(disk_id).strip()

    print(f"\n{RED}{BOLD}========================================================================{RESET}")
    print(f"{RED}{BOLD}   ⚠️  DANGER: WIPE & FORMAT ENTIRE DISK {d_str} {RESET}")
    print(f"{RED}{BOLD}========================================================================{RESET}\n")

    if is_system_disk(d_str):
        print(f"{RED}{BOLD}❌ ERROR: Disk {d_str} is the Windows system or boot disk.{RESET}")
        print(f"{RED}Wiping this physical disk is strictly prohibited to protect the operating system.{RESET}\n")
        return

    print(f"  {DIM}Target Disk:{RESET}      {WHITE}{BOLD}Disk {d_str}{RESET}")
    print(f"  {DIM}Partition Style:{RESET}  {WHITE}{partition_style}{RESET}")
    print(f"  {DIM}File System:{RESET}      {WHITE}{file_system}{RESET}")
    print(f"  {DIM}Volume Label:{RESET}     {WHITE}{label}{RESET}")
    print(f"  {DIM}Format Type:{RESET}      {WHITE}{'Quick Format' if quick else 'Full Format'}{RESET}\n")

    print(f"{RED}{BOLD}CRITICAL WARNING:{RESET}")
    print(f"{YELLOW}This operation will completely CLEAN ALL PARTITIONS from Disk {d_str} and erase all data.{RESET}")
    print(f"{YELLOW}A single fresh volume will be created spanning 100% of the drive (as when brand new).{RESET}\n")

    expected_confirm = f"DISK {d_str}"
    try:
        confirm = input(f"Type '{expected_confirm}' to confirm wiping and formatting entire drive: ").strip()
    except (KeyboardInterrupt, EOFError):
        print(f"\n{YELLOW}Format aborted by user.{RESET}\n")
        return

    if confirm.upper() != expected_confirm.upper():
        print(f"\n{YELLOW}Confirmation mismatch ('{confirm}' != '{expected_confirm}'). Operation cancelled.{RESET}\n")
        return

    print(f"\n{CYAN}⚡ Cleaning all partitions and formatting Disk {d_str}... Please wait.{RESET}")
    result = clean_and_format_disk(
        disk_id=d_str,
        partition_style=partition_style,
        file_system=file_system,
        label=label,
        quick=quick,
    )

    if result.get("success"):
        print(f"\n{GREEN}{BOLD}✅ SUCCESS: {result.get('message')}{RESET}\n")
    else:
        print(f"\n{RED}{BOLD}❌ FAILED: {result.get('error')}{RESET}\n")


def main():
    parser = argparse.ArgumentParser(
        description="DiskinfoBT2 — Terminal Disk Monitor & Formatter",
        epilog="Examples:\n  python cli.py\n  python cli.py --clean-disk 1 --fs NTFS --label MyData\n  python cli.py --format E --fs NTFS --label MyData\n  python cli.py --format E --fs exFAT --label USB_STICK",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--clean-disk", dest="clean_disk", metavar="DISK_NUM",
        help="Wipe all partitions and format entire physical disk as 1 fresh volume (e.g. 1)",
    )
    parser.add_argument(
        "--style", dest="style", default="GPT", choices=["GPT", "MBR"],
        help="Partition style when formatting entire disk (default: GPT)",
    )
    parser.add_argument(
        "--format", dest="drive", metavar="DRIVE",
        help="Format an individual drive volume (e.g. E or E:)",
    )
    parser.add_argument(
        "--fs", dest="fs", default="NTFS", choices=["NTFS", "FAT32", "exFAT"],
        help="Target file system (default: NTFS)",
    )
    parser.add_argument(
        "--label", dest="label", default="New Volume",
        help="Volume label (default: 'New Volume')",
    )
    parser.add_argument(
        "--full", dest="full", action="store_true",
        help="Perform full format instead of quick format",
    )

    args = parser.parse_args()

    if args.clean_disk is not None:
        clean_disk_cli(
            disk_id=args.clean_disk,
            partition_style=args.style,
            file_system=args.fs,
            label=args.label,
            quick=not args.full,
        )
    elif args.drive:
        format_drive_cli(
            drive_letter=args.drive,
            file_system=args.fs,
            label=args.label,
            quick=not args.full,
        )
    else:
        display_terminal_info()


if __name__ == "__main__":
    main()
