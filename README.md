# DiskinfoBT2

A modern Windows desktop application for viewing comprehensive disk information — including internal drives and USB devices.

## Features

- **Real-time Disk Detection** — Internal SATA, NVMe, and USB drives
- **S.M.A.R.T. Data** — Power-on hours, temperature, wear level, error counts
- **Health Monitoring** — Visual health percentage with color-coded indicators
- **Volume Details** — Partition layout, drive letters, usage bars
- **Data Recovery** — Built-in, read-only NTFS MFT scan with selectable deleted-file recovery
- **Drive Formatting** — Format secondary/external drives to NTFS, FAT32, or exFAT with customizable volume labels and allocation unit sizes
- **System Safeguards** — Strict protection prevents accidental formatting of Windows system/boot partitions
- **Modern Dark UI** — Clean card-based interface built with CustomTkinter
- **Administrator Mode** — Auto-elevates for full hardware access

## Information Displayed

| Field | Description |
|-------|-------------|
| Capacity | Total disk size |
| Brand | Manufacturer name |
| Storage Type | SSD / HDD / NVMe |
| Interface | SATA / NVMe / USB / ATA |
| Power On Hours | Total hours + days/hours breakdown |
| Temperature | Current disk temperature |
| Disk Health | Drive-reported endurance percentage when available; otherwise a clearly labeled condition-score estimate and SMART sector errors |
| Serial Number | Drive serial |
| Firmware | Firmware version |
| Read/Write Errors | Error counters from S.M.A.R.T. |
| Volumes | Drive letters, file systems, usage |

## Requirements

- Windows 10 / 11
- Python 3.10–3.14
- Administrator privileges (for S.M.A.R.T. access and raw NTFS reads during recovery)
- Optional: [smartmontools](https://www.smartmontools.org/) enables the additional USB/SAT SMART and temperature fallback (the enclosure must pass SMART commands)

An HDD does not report a universal remaining-life percentage. When no endurance metric is available, SMART sector-count estimates subtract 6 points per reallocated sector, 15 per pending sector, and 20 per uncorrectable sector (clamped to 0-100). A caution with no counts maps to 50. These are condition scores, not measured lifespan. USB enclosures may block SMART access even with smartmontools installed.

## Quick Start

### Option 1: Use the installer batch file
```
Double-click install_and_run.bat
```

### Option 2: Manual setup
```bash
pip install -r requirements.txt
python app.py
```

The app will automatically request Administrator elevation via UAC.

## Recover Deleted Data

Select a disk and click **Recover Deleted Data** in its volumes section. The built-in scanner reads deleted entries from the source volume's NTFS Master File Table (MFT), reports the percentage of MFT records scanned, and lists discovered files and folders in a selectable tree. Select entries and click **Restore Selected** to recover them into a new folder at the root of the source volume. Unrestored results are retained and labeled when scanning again in the same recovery window. No separate recovery application is required. The scanner supports NTFS volumes; it is not raw-disk file carving and cannot restore data whose MFT records or content have been overwritten. SSD TRIM, encryption, or damaged records can also prevent recovery. Stop using the source drive immediately; restoring files to it may overwrite other recoverable data.

Scanning opens the source for reading only. Before writing recovered files to the source volume, the app stages their data in temporary storage so the output writes do not overwrite unread source extents. Common photo formats are integrity-checked and flagged if they fail to decode, but this cannot repair data that was already overwritten. Staging can require substantial temporary disk space or memory. Restoring to the source volume can still overwrite other deleted data; use a separate disk if preserving the most recoverable data is the priority.

### Build a Windows setup executable
Install Python 3.10–3.14 and [Inno Setup 6 or later](https://jrsoftware.org/isinfo.php), then run:
```
build_installer.bat
```
The installer will be created at `dist\DiskinfoBT2-Setup.exe`.

## Drive Formatting

### Format Entire Physical Drive (Clean All Partitions & Make As Brand New)
Wipes all existing partitions on a physical drive, initializes it (GPT or MBR), creates 1 fresh partition covering 100% of the drive space, and formats it:

**In the GUI:**
1. Select any non-system disk in the sidebar.
2. Click **⚡ Format Entire Drive...** in the disk header (or in the Volumes section).
3. Review the partitions that will be deleted.
4. Select **Partition Style** (GPT or MBR), **File System** (NTFS, exFAT, or FAT32), and **Volume Label**.
5. Check the confirmation checkbox and type `DISK <number>` (e.g. `DISK 1`) into the verification box to unlock the format button.
6. Confirm in the prompt to begin the clean and reformat process. The app will automatically refresh once the fresh drive is ready!

**In the CLI:**
```bash
# Clean all partitions and format entire disk as 1 fresh volume
python cli.py --clean-disk 1 --fs NTFS --label "My Drive"

# Clean and format external USB drive as exFAT
python cli.py --clean-disk 1 --fs exFAT --label "USB Flash"
```

### Format Individual Partition / Volume
Format an individual volume without touching other partitions on the disk:
- Click **⚡ Format** on any eligible volume row in the **VOLUMES & PARTITIONS** table.
- Or via CLI: `python cli.py --format E --fs NTFS --label Storage`

## Dependencies

- `customtkinter` — Modern themed Tkinter widgets
- `Pillow` — Image processing support
- `dissect.ntfs` — In-app read-only NTFS MFT parsing and file-data recovery

## Screenshots

The app features a dark-themed interface with:
- Left sidebar listing all detected disks with type icons and health dots
- Right panel showing detailed info cards, health gauge, and volume table

## Author

**BT2** — DiskinfoBT2 v1.0.0

