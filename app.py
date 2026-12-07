"""
DiskinfoBT2 — Modern Disk Information Desktop Application
A professional Windows desktop app to view real-time disk information,
including S.M.A.R.T. data, health status, and volume details.

Run as Administrator for full S.M.A.R.T. access.
"""

import sys
import os
import ctypes
import threading
import time
import webbrowser
import customtkinter as ctk
from tkinter import ttk
from typing import Optional, List, Dict, Any

from data_recovery import (
    RecoveryError,
    build_ntfs_result_tree,
    merge_recovery_candidates,
    normalize_drive_letter,
    recover_selected_ntfs_items,
    scan_deleted_ntfs_items,
)
from disk_info import (
    collect_all_disk_data,
    format_size,
    is_system_drive,
    is_system_disk,
    format_volume,
    clean_and_format_disk,
    sanitize_volume_label,
)

# ══════════════════════════════════════════════════════════════════════════════
# Theme & Constants
# ══════════════════════════════════════════════════════════════════════════════

APP_NAME = "DiskinfoBT2"
APP_VERSION = "1.0.0"
WINDOW_SIZE = "1200x780"
MIN_SIZE = (1000, 650)

# Color palette (dark theme)
COLORS = {
    "bg_dark":        "#0d1117",
    "bg_sidebar":     "#161b22",
    "bg_card":        "#1c2333",
    "bg_card_hover":  "#242d3d",
    "bg_header":      "#0d1117",
    "accent":         "#58a6ff",
    "accent_hover":   "#79b8ff",
    "text_primary":   "#e6edf3",
    "text_secondary": "#8b949e",
    "text_muted":     "#484f58",
    "border":         "#30363d",
    "green":          "#3fb950",
    "yellow":         "#d29922",
    "orange":         "#db6d28",
    "red":            "#f85149",
    "blue":           "#58a6ff",
    "purple":         "#bc8cff",
    "selected":       "#1f3a5f",
    "divider":        "#21262d",
}

DISK_ICONS = {
    "SSD":   "⚡",
    "HDD":   "💿",
    "NVMe":  "🚀",
    "USB":   "🔌",
    "SD":    "💳",
    "MMC":   "💳",
    "Unknown": "💾",
}

CARD_ICONS = {
    "capacity":    "💾",
    "brand":       "🏭",
    "type":        "📀",
    "interface":   "🔗",
    "power_on":    "⏱️",
    "temperature": "🌡️",
    "serial":      "🔑",
    "firmware":    "📋",
    "errors":      "⚠️",
}


def get_disk_icon(disk: dict) -> str:
    """Get an appropriate icon for the disk type."""
    bus = disk.get("bus_type", "")
    stype = disk.get("storage_type", "")
    if bus == "USB":
        return DISK_ICONS["USB"]
    if bus == "NVMe":
        return DISK_ICONS["NVMe"]
    if bus in ("SD", "MMC"):
        return DISK_ICONS.get(bus, DISK_ICONS["Unknown"])
    return DISK_ICONS.get(stype, DISK_ICONS["Unknown"])


def health_color(pct: Optional[int], status: str = "") -> str:
    """Return a color based on health percentage or SMART condition."""
    normalized_status = (status or "").lower()
    if any(term in normalized_status for term in (
        "unhealthy", "critical", "failure", "pred fail", "error",
    )):
        return COLORS["red"]
    if pct is not None and pct < 30:
        return COLORS["red"]
    if any(term in normalized_status for term in ("caution", "warning", "degraded")):
        return COLORS["yellow"]
    if pct is None:
        return COLORS["text_muted"]
    if pct >= 80:
        return COLORS["green"]
    if pct >= 50:
        return COLORS["yellow"]
    if pct >= 30:
        return COLORS["orange"]
    return COLORS["red"]


def resource_path(relative_path: str) -> str:
    """Resolve bundled and source-tree assets."""
    base_path = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base_path, relative_path)


# ══════════════════════════════════════════════════════════════════════════════
# UI Components
# ══════════════════════════════════════════════════════════════════════════════

class InfoCard(ctk.CTkFrame):
    """A styled card displaying a single piece of disk information."""

    def __init__(self, parent, icon: str, title: str, value: str,
                 subtitle: str = "", value_color: str = None, **kwargs):
        super().__init__(
            parent,
            fg_color=COLORS["bg_card"],
            corner_radius=12,
            border_width=1,
            border_color=COLORS["border"],
            **kwargs,
        )

        self.grid_columnconfigure(0, weight=1)

        # Icon + Title row
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="w", padx=16, pady=(14, 2))

        ctk.CTkLabel(
            header, text=icon, font=ctk.CTkFont(size=16),
            text_color=COLORS["accent"],
        ).pack(side="left", padx=(0, 6))

        ctk.CTkLabel(
            header, text=title.upper(),
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=COLORS["text_secondary"],
        ).pack(side="left")

        # Value
        ctk.CTkLabel(
            self, text=value,
            font=ctk.CTkFont(size=20, weight="bold"),
            text_color=value_color or COLORS["text_primary"],
            anchor="w",
        ).grid(row=1, column=0, sticky="w", padx=16, pady=(0, 2))

        # Subtitle
        if subtitle:
            ctk.CTkLabel(
                self, text=subtitle,
                font=ctk.CTkFont(size=11),
                text_color=COLORS["text_muted"],
                anchor="w",
            ).grid(row=2, column=0, sticky="w", padx=16, pady=(0, 12))
        else:
            # Spacer
            ctk.CTkLabel(self, text="", height=4).grid(row=2, column=0, pady=(0, 8))


class HealthCard(ctk.CTkFrame):
    """A wide card showing disk health with a progress bar."""

    def __init__(self, parent, health_pct: Optional[int],
                 health_status: str, wear: Any = None,
                 health_details: str = "", **kwargs):
        super().__init__(
            parent,
            fg_color=COLORS["bg_card"],
            corner_radius=12,
            border_width=1,
            border_color=COLORS["border"],
            **kwargs,
        )
        self.grid_columnconfigure(0, weight=1)

        color = health_color(health_pct, health_status)

        # Header
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 6))
        header.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            header, text="❤️  DISK HEALTH",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=COLORS["text_secondary"],
        ).grid(row=0, column=0, sticky="w")

        pct_text = f"{health_pct}%" if health_pct is not None else health_status
        ctk.CTkLabel(
            header, text=pct_text,
            font=ctk.CTkFont(size=28 if health_pct is not None else 18, weight="bold"),
            text_color=color,
        ).grid(row=0, column=1, sticky="e")

        status_row = 1
        if health_pct is not None:
            bar = ctk.CTkProgressBar(
                self, height=18, corner_radius=9,
                progress_color=color,
                fg_color=COLORS["divider"],
            )
            bar.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 8))
            bar.set(health_pct / 100.0)
            status_row = 2

        # Status line
        status_parts = [f"Status: {health_status}"]
        if health_details:
            status_parts.append(health_details)
        if wear is not None and isinstance(wear, (int, float)):
            status_parts.append(f"Wear Level: {wear}%")
        status_text = "  •  ".join(status_parts)

        ctk.CTkLabel(
            self, text=status_text,
            font=ctk.CTkFont(size=12),
            text_color=COLORS["text_muted"],
        ).grid(row=status_row, column=0, sticky="w", padx=16, pady=(0, 14))


class ConfirmDialog(ctk.CTkToplevel):
    """A modal confirmation popup for destructive actions like drive formatting."""

    def __init__(self, parent, title: str, message: str,
                 confirm_text: str = "Confirm", confirm_color: str = "#dc2626"):
        super().__init__(parent)
        self.result = False
        self.title(title)
        self.geometry("440x240")
        self.resizable(False, False)
        self.configure(fg_color=COLORS["bg_dark"])
        self.transient(parent)
        self.grab_set()

        self.grid_columnconfigure(0, weight=1)

        msg_frame = ctk.CTkFrame(self, fg_color="transparent")
        msg_frame.grid(row=0, column=0, sticky="nsew", padx=24, pady=(24, 12))

        ctk.CTkLabel(
            msg_frame, text="⚠️", font=ctk.CTkFont(size=32),
        ).pack(side="left", padx=(0, 16), anchor="n")

        ctk.CTkLabel(
            msg_frame, text=message,
            font=ctk.CTkFont(size=12),
            text_color=COLORS["text_primary"],
            wraplength=320,
            justify="left",
        ).pack(side="left", fill="both", expand=True)

        btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        btn_frame.grid(row=1, column=0, sticky="ew", padx=24, pady=(8, 20))
        btn_frame.grid_columnconfigure((0, 1), weight=1)

        ctk.CTkButton(
            btn_frame, text="Cancel", width=120, height=34,
            corner_radius=8,
            fg_color=COLORS["bg_card"],
            hover_color=COLORS["bg_card_hover"],
            border_width=1, border_color=COLORS["border"],
            text_color=COLORS["text_primary"],
            command=self._on_cancel,
        ).grid(row=0, column=0, padx=6, sticky="e")

        ctk.CTkButton(
            btn_frame, text=confirm_text, width=140, height=34,
            corner_radius=8,
            fg_color=confirm_color,
            hover_color="#b91c1c",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._on_confirm,
        ).grid(row=0, column=1, padx=6, sticky="w")

        self.after(10, self._center_over_parent)
        self.wait_window(self)

    def _center_over_parent(self):
        try:
            self.update_idletasks()
            w, h = 440, 240
            pw, ph = self.master.winfo_width(), self.master.winfo_height()
            px, py = self.master.winfo_x(), self.master.winfo_y()
            x = px + max(0, (pw - w) // 2)
            y = py + max(0, (ph - h) // 2)
            self.geometry(f"{w}x{h}+{x}+{y}")
            self.lift()
            self.focus_force()
        except Exception:
            pass

    def _on_confirm(self):
        self.result = True
        self.destroy()

    def _on_cancel(self):
        self.result = False
        self.destroy()


class FormatDialog(ctk.CTkToplevel):
    """A full-featured modal dialog for formatting a drive volume with safeguards."""

    def __init__(self, parent, volume: dict, disk: Optional[dict] = None, on_success=None):
        super().__init__(parent)
        self.parent = parent
        self.volume = volume
        self.disk = disk or {}
        self.on_success = on_success
        self._is_formatting = False

        dl_raw = volume.get("drive_letter", "")
        self.letter = dl_raw.replace(":", "").strip().upper()

        self.title(f"Format Drive {self.letter}:")
        self.geometry("490x650")
        self.resizable(False, False)
        self.configure(fg_color=COLORS["bg_dark"])

        self.transient(parent)
        self.grab_set()

        self._build_ui()
        self.after(20, self._center_over_parent)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _center_over_parent(self):
        try:
            self.update_idletasks()
            w, h = 490, 650
            pw, ph = self.parent.winfo_width(), self.parent.winfo_height()
            px, py = self.parent.winfo_x(), self.parent.winfo_y()
            x = px + max(0, (pw - w) // 2)
            y = py + max(0, (ph - h) // 2)
            self.geometry(f"{w}x{h}+{x}+{y}")
            self.lift()
            self.focus_force()
        except Exception:
            pass

    def _build_ui(self):
        self.grid_columnconfigure(0, weight=1)

        # ── Header ────────────────────────────────────────────────────────
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=24, pady=(20, 10))

        ctk.CTkLabel(
            header, text="⚡", font=ctk.CTkFont(size=26),
        ).pack(side="left", padx=(0, 12))

        title_box = ctk.CTkFrame(header, fg_color="transparent")
        title_box.pack(side="left")

        ctk.CTkLabel(
            title_box, text=f"Format Drive {self.letter}:",
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color=COLORS["text_primary"],
        ).pack(anchor="w")

        disk_name = self.disk.get("model") or self.disk.get("name") or "Storage Drive"
        disk_name_short = disk_name if len(disk_name) <= 35 else disk_name[:33] + "…"
        ctk.CTkLabel(
            title_box, text=f"{disk_name_short}  •  {self.volume.get('size_gb', 0):.1f} GB",
            font=ctk.CTkFont(size=11),
            text_color=COLORS["text_secondary"],
        ).pack(anchor="w")

        # ── Target Details Card ───────────────────────────────────────────
        card = ctk.CTkFrame(
            self, fg_color=COLORS["bg_card"], corner_radius=10,
            border_width=1, border_color=COLORS["border"],
        )
        card.grid(row=1, column=0, sticky="ew", padx=24, pady=(0, 12))
        card.grid_columnconfigure((0, 1, 2), weight=1)

        curr_label = self.volume.get("label") or "None"
        curr_fs = self.volume.get("file_system") or "Unknown"
        curr_size = f"{self.volume.get('size_gb', 0):.1f} GB"

        for idx, (lbl, val) in enumerate([("Volume", f"{self.letter}: ({curr_label})"),
                                           ("Current FS", curr_fs),
                                           ("Capacity", curr_size)]):
            ctk.CTkLabel(card, text=lbl.upper(), font=ctk.CTkFont(size=10, weight="bold"),
                         text_color=COLORS["text_muted"]).grid(row=0, column=idx, padx=12, pady=(10, 2), sticky="w")
            ctk.CTkLabel(card, text=val, font=ctk.CTkFont(size=12, weight="bold"),
                         text_color=COLORS["text_primary"]).grid(row=1, column=idx, padx=12, pady=(0, 10), sticky="w")

        # ── Options ───────────────────────────────────────────────────────
        opts = ctk.CTkFrame(self, fg_color="transparent")
        opts.grid(row=2, column=0, sticky="ew", padx=24)
        opts.grid_columnconfigure(1, weight=1)

        # File System
        ctk.CTkLabel(opts, text="File System:", font=ctk.CTkFont(size=12, weight="bold"),
                     text_color=COLORS["text_secondary"]).grid(row=0, column=0, sticky="w", pady=6)

        fs_opts = ["NTFS", "exFAT", "FAT32"]
        default_fs = curr_fs if curr_fs in fs_opts else "NTFS"
        self.fs_menu = ctk.CTkOptionMenu(
            opts, values=fs_opts,
            fg_color=COLORS["bg_card"],
            button_color=COLORS["border"],
            button_hover_color=COLORS["accent"],
            text_color=COLORS["text_primary"],
            width=220,
        )
        self.fs_menu.set(default_fs)
        self.fs_menu.grid(row=0, column=1, sticky="e", pady=6)

        # Allocation Unit Size
        ctk.CTkLabel(opts, text="Allocation Size:", font=ctk.CTkFont(size=12, weight="bold"),
                     text_color=COLORS["text_secondary"]).grid(row=1, column=0, sticky="w", pady=6)

        alloc_opts = ["Default", "4096 bytes", "8192 bytes", "16 KB", "32 KB", "64 KB"]
        self.alloc_menu = ctk.CTkOptionMenu(
            opts, values=alloc_opts,
            fg_color=COLORS["bg_card"],
            button_color=COLORS["border"],
            button_hover_color=COLORS["accent"],
            text_color=COLORS["text_primary"],
            width=220,
        )
        self.alloc_menu.set("Default")
        self.alloc_menu.grid(row=1, column=1, sticky="e", pady=6)

        # Volume Label
        ctk.CTkLabel(opts, text="Volume Label:", font=ctk.CTkFont(size=12, weight="bold"),
                     text_color=COLORS["text_secondary"]).grid(row=2, column=0, sticky="w", pady=6)

        self.label_entry = ctk.CTkEntry(
            opts,
            placeholder_text="Enter volume label",
            fg_color=COLORS["bg_card"],
            border_color=COLORS["border"],
            text_color=COLORS["text_primary"],
            width=220,
        )
        if self.volume.get("label"):
            self.label_entry.insert(0, self.volume.get("label"))
        self.label_entry.grid(row=2, column=1, sticky="e", pady=6)

        # Quick format checkbox
        self.quick_var = ctk.BooleanVar(value=True)
        self.quick_check = ctk.CTkCheckBox(
            opts, text="Quick Format (recommended)",
            variable=self.quick_var,
            font=ctk.CTkFont(size=12),
            fg_color=COLORS["accent"],
            hover_color=COLORS["accent_hover"],
            text_color=COLORS["text_primary"],
        )
        self.quick_check.grid(row=3, column=0, columnspan=2, sticky="w", pady=(8, 8))

        # ── Warning Banner ────────────────────────────────────────────────
        warn_frame = ctk.CTkFrame(
            self, fg_color="#211012", corner_radius=10,
            border_width=1, border_color="#7f1d1d",
        )
        warn_frame.grid(row=3, column=0, sticky="ew", padx=24, pady=(8, 8))
        warn_frame.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            warn_frame, text="⚠️", font=ctk.CTkFont(size=22),
            text_color=COLORS["red"],
        ).grid(row=0, column=0, padx=(12, 8), pady=12, sticky="n")

        warn_text = (
            f"Formatting will permanently ERASE ALL DATA on drive {self.letter}:.\n"
            "All existing files cannot be recovered. Ensure you have backups."
        )
        ctk.CTkLabel(
            warn_frame, text=warn_text, font=ctk.CTkFont(size=11),
            text_color="#fca5a5", justify="left", wraplength=370,
        ).grid(row=0, column=1, padx=(0, 12), pady=12, sticky="w")

        # Confirmation Checkbox
        self.confirm_var = ctk.BooleanVar(value=False)
        self.confirm_check = ctk.CTkCheckBox(
            self,
            text=f"I understand that all data on {self.letter}: will be lost",
            variable=self.confirm_var,
            command=self._on_confirm_toggle,
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color=COLORS["red"],
            hover_color="#b91c1c",
            text_color=COLORS["text_secondary"],
        )
        self.confirm_check.grid(row=4, column=0, sticky="w", padx=26, pady=(4, 10))

        # ── Progress & Status ─────────────────────────────────────────────
        self.progress_bar = ctk.CTkProgressBar(
            self, height=8, corner_radius=4,
            fg_color=COLORS["divider"],
            progress_color=COLORS["accent"],
        )
        self.progress_bar.grid(row=5, column=0, sticky="ew", padx=24, pady=(2, 4))
        self.progress_bar.set(0)

        self.status_label = ctk.CTkLabel(
            self, text="Ready to format", font=ctk.CTkFont(size=11),
            text_color=COLORS["text_muted"], anchor="w",
        )
        self.status_label.grid(row=6, column=0, sticky="w", padx=26, pady=(0, 8))

        # ── Action Buttons ────────────────────────────────────────────────
        btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        btn_frame.grid(row=7, column=0, sticky="ew", padx=24, pady=(4, 16))
        btn_frame.grid_columnconfigure((0, 1), weight=1)

        self.cancel_btn = ctk.CTkButton(
            btn_frame, text="Cancel", width=130, height=36,
            corner_radius=8,
            fg_color=COLORS["bg_card"],
            hover_color=COLORS["bg_card_hover"],
            border_width=1, border_color=COLORS["border"],
            text_color=COLORS["text_primary"],
            command=self._on_close,
        )
        self.cancel_btn.grid(row=0, column=0, padx=(0, 8), sticky="e")

        self.format_btn = ctk.CTkButton(
            btn_frame, text=f"⚡ Format {self.letter}:", width=150, height=36,
            corner_radius=8,
            fg_color="#b91c1c",
            hover_color="#dc2626",
            font=ctk.CTkFont(size=12, weight="bold"),
            state="disabled",
            command=self._start_format_flow,
        )
        self.format_btn.grid(row=0, column=1, padx=(8, 0), sticky="w")

    def _on_confirm_toggle(self):
        if self._is_formatting:
            return
        if self.confirm_var.get():
            self.format_btn.configure(state="normal")
        else:
            self.format_btn.configure(state="disabled")

    def _start_format_flow(self):
        if self._is_formatting:
            return

        # Double check with modal
        dialog = ConfirmDialog(
            self,
            title=f"Format Drive {self.letter}:?",
            message=(
                f"Are you sure you want to format Drive {self.letter}:?\n\n"
                f"All files and data will be permanently deleted.\n"
                f"File System: {self.fs_menu.get()}   |   Quick: {'Yes' if self.quick_var.get() else 'No'}"
            ),
            confirm_text=f"Format {self.letter}:",
            confirm_color="#b91c1c",
        )
        if not dialog.result:
            return

        self._set_formatting_ui_state(True)
        self.status_label.configure(
            text=f"⏳ Formatting drive {self.letter}:... Please wait.",
            text_color=COLORS["accent"],
        )
        self.progress_bar.configure(mode="indeterminate", progress_color=COLORS["accent"])
        self.progress_bar.start()

        fs = self.fs_menu.get()
        label = self.label_entry.get().strip()
        alloc = self.alloc_menu.get()
        quick = self.quick_var.get()
        cluster_arg = None if alloc == "Default" else alloc

        def _worker():
            res = format_volume(
                drive_letter=self.letter,
                file_system=fs,
                label=label,
                quick=quick,
                cluster_size=cluster_arg,
            )
            self.after(0, lambda: self._on_format_finished(res))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_format_finished(self, result: dict):
        self._set_formatting_ui_state(False)
        self.progress_bar.stop()
        self.progress_bar.configure(mode="determinate")

        if result.get("success"):
            self.progress_bar.set(1.0)
            self.progress_bar.configure(progress_color=COLORS["green"])
            self.status_label.configure(
                text=f"✅ {result.get('message', 'Drive formatted successfully.')}",
                text_color=COLORS["green"],
            )
            self.cancel_btn.configure(text="Close", state="normal")
            self.format_btn.configure(state="disabled")
            self.confirm_check.configure(state="disabled")
            if self.on_success:
                try:
                    self.on_success()
                except Exception:
                    pass
        else:
            self.progress_bar.set(0.0)
            self.progress_bar.configure(progress_color=COLORS["red"])
            err_msg = result.get("error", "Format failed.")
            self.status_label.configure(
                text=f"❌ {err_msg}",
                text_color=COLORS["red"],
            )
            self.cancel_btn.configure(state="normal")
            self.format_btn.configure(state="normal" if self.confirm_var.get() else "disabled")

    def _set_formatting_ui_state(self, is_formatting: bool):
        self._is_formatting = is_formatting
        state = "disabled" if is_formatting else "normal"
        self.fs_menu.configure(state=state)
        self.alloc_menu.configure(state=state)
        self.label_entry.configure(state=state)
        self.quick_check.configure(state=state)
        self.confirm_check.configure(state=state)
        self.cancel_btn.configure(state=state)
        self.format_btn.configure(state="disabled")

    def _on_close(self):
        if self._is_formatting:
            return  # Prevent closing while format is running
        self.grab_release()
        self.destroy()


class FormatEntireDiskDialog(ctk.CTkToplevel):
    """
    Modal dialog to completely clean, re-initialize, and format an entire physical disk
    as a brand-new drive with 1 single partition spanning the whole disk.
    Includes strict safeguards against system disk destruction.
    """

    def __init__(self, parent, disk: dict, on_success=None):
        super().__init__(parent)
        self.parent = parent
        self.disk = disk
        self.disk_id = str(disk.get("device_id", "")).strip()
        self.disk_name = disk.get("model") or disk.get("name") or f"Disk {self.disk_id}"
        self.on_success = on_success
        self._is_formatting = False

        self.title(f"Format Entire Drive — Disk {self.disk_id}")
        self.geometry("520x720")
        self.resizable(False, False)
        self.configure(fg_color=COLORS["bg_dark"])

        self.transient(parent)
        self.grab_set()

        self._build_ui()
        self.after(20, self._center_over_parent)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _center_over_parent(self):
        try:
            self.update_idletasks()
            w, h = 520, 720
            pw, ph = self.parent.winfo_width(), self.parent.winfo_height()
            px, py = self.parent.winfo_x(), self.parent.winfo_y()
            x = px + max(0, (pw - w) // 2)
            y = py + max(0, (ph - h) // 2)
            self.geometry(f"{w}x{h}+{x}+{y}")
            self.lift()
            self.focus_force()
        except Exception:
            pass

    def _build_ui(self):
        self.grid_columnconfigure(0, weight=1)

        # ── Header ────────────────────────────────────────────────────────
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=24, pady=(18, 10))

        ctk.CTkLabel(
            header, text="⚡", font=ctk.CTkFont(size=28),
        ).pack(side="left", padx=(0, 12))

        title_box = ctk.CTkFrame(header, fg_color="transparent")
        title_box.pack(side="left")

        ctk.CTkLabel(
            title_box, text=f"Format Entire Drive (Disk {self.disk_id})",
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color=COLORS["text_primary"],
        ).pack(anchor="w")

        ctk.CTkLabel(
            title_box, text="Clean all partitions & create 1 single new partition (like new out-of-the-box)",
            font=ctk.CTkFont(size=11),
            text_color=COLORS["text_secondary"],
        ).pack(anchor="w")

        # ── Target Disk Info & Partitions to be deleted ───────────────────
        card = ctk.CTkFrame(
            self, fg_color=COLORS["bg_card"], corner_radius=10,
            border_width=1, border_color=COLORS["border"],
        )
        card.grid(row=1, column=0, sticky="ew", padx=24, pady=(0, 10))
        card.grid_columnconfigure(0, weight=1)

        # Disk summary
        summary_txt = f"{self.disk_name}  •  {self.disk.get('capacity_display', 'N/A')}  •  {self.disk.get('bus_type', '')}"
        ctk.CTkLabel(
            card, text=summary_txt, font=ctk.CTkFont(size=12, weight="bold"),
            text_color=COLORS["text_primary"], anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(10, 4))

        # List existing partitions that will be deleted
        vols = self.disk.get("volumes", [])
        named_vols = [v for v in vols if v.get("drive_letter") or v.get("size_gb")]

        part_box = ctk.CTkFrame(card, fg_color=COLORS["bg_dark"], corner_radius=6)
        part_box.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 10))
        part_box.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            part_box, text="Partitions that will be wiped & removed:",
            font=ctk.CTkFont(size=10, weight="bold"),
            text_color=COLORS["red"], anchor="w",
        ).pack(anchor="w", padx=8, pady=(6, 2))

        if named_vols:
            for v in named_vols:
                dl = v.get("drive_letter") or "Unassigned"
                sz = f"{v.get('size_gb', 0):.1f} GB"
                fs = v.get("file_system") or "RAW"
                lbl = f"[{v.get('label')}]" if v.get("label") else ""
                txt = f"  ❌ {dl}  {sz}  {fs}  {lbl}"
                ctk.CTkLabel(
                    part_box, text=txt, font=ctk.CTkFont(size=11),
                    text_color=COLORS["text_secondary"], anchor="w",
                ).pack(anchor="w", padx=8, pady=1)
        else:
            ctk.CTkLabel(
                part_box, text="  (No active partitions found - raw/unallocated drive)",
                font=ctk.CTkFont(size=11), text_color=COLORS["text_muted"], anchor="w",
            ).pack(anchor="w", padx=8, pady=2)

        # ── New Drive Options ─────────────────────────────────────────────
        opts = ctk.CTkFrame(self, fg_color="transparent")
        opts.grid(row=2, column=0, sticky="ew", padx=24)
        opts.grid_columnconfigure(1, weight=1)

        # Partition Style
        ctk.CTkLabel(opts, text="Partition Style:", font=ctk.CTkFont(size=12, weight="bold"),
                     text_color=COLORS["text_secondary"]).grid(row=0, column=0, sticky="w", pady=5)

        self.style_menu = ctk.CTkOptionMenu(
            opts, values=["GPT (Recommended)", "MBR (Legacy)"],
            fg_color=COLORS["bg_card"],
            button_color=COLORS["border"],
            button_hover_color=COLORS["accent"],
            text_color=COLORS["text_primary"],
            width=230,
        )
        self.style_menu.set("GPT (Recommended)")
        self.style_menu.grid(row=0, column=1, sticky="e", pady=5)

        # File System
        ctk.CTkLabel(opts, text="File System:", font=ctk.CTkFont(size=12, weight="bold"),
                     text_color=COLORS["text_secondary"]).grid(row=1, column=0, sticky="w", pady=5)

        is_usb = self.disk.get("bus_type") == "USB"
        default_fs = "exFAT (USB/Cross-Platform)" if is_usb else "NTFS (Windows Default)"
        self.fs_menu = ctk.CTkOptionMenu(
            opts, values=["NTFS (Windows Default)", "exFAT (USB/Cross-Platform)", "FAT32"],
            fg_color=COLORS["bg_card"],
            button_color=COLORS["border"],
            button_hover_color=COLORS["accent"],
            text_color=COLORS["text_primary"],
            width=230,
        )
        self.fs_menu.set(default_fs)
        self.fs_menu.grid(row=1, column=1, sticky="e", pady=5)

        # Volume Label
        ctk.CTkLabel(opts, text="New Volume Label:", font=ctk.CTkFont(size=12, weight="bold"),
                     text_color=COLORS["text_secondary"]).grid(row=2, column=0, sticky="w", pady=5)

        self.label_entry = ctk.CTkEntry(
            opts,
            placeholder_text="e.g. MyDrive",
            fg_color=COLORS["bg_card"],
            border_color=COLORS["border"],
            text_color=COLORS["text_primary"],
            width=230,
        )
        self.label_entry.insert(0, "New Volume")
        self.label_entry.grid(row=2, column=1, sticky="e", pady=5)

        # Quick format checkbox
        self.quick_var = ctk.BooleanVar(value=True)
        self.quick_check = ctk.CTkCheckBox(
            opts, text="Quick Format (recommended, takes seconds)",
            variable=self.quick_var,
            font=ctk.CTkFont(size=12),
            fg_color=COLORS["accent"],
            hover_color=COLORS["accent_hover"],
            text_color=COLORS["text_primary"],
        )
        self.quick_check.grid(row=3, column=0, columnspan=2, sticky="w", pady=(6, 4))

        # ── Danger / Wipe Alert ───────────────────────────────────────────
        danger_frame = ctk.CTkFrame(
            self, fg_color="#211012", corner_radius=10,
            border_width=1, border_color="#7f1d1d",
        )
        danger_frame.grid(row=3, column=0, sticky="ew", padx=24, pady=(6, 6))
        danger_frame.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(
            danger_frame, text="⚠️", font=ctk.CTkFont(size=24),
            text_color=COLORS["red"],
        ).grid(row=0, column=0, padx=(12, 8), pady=10, sticky="n")

        danger_text = (
            f"DANGER: This will completely WIPE DISK {self.disk_id}.\n"
            "ALL existing partitions will be deleted and ALL DATA lost permanently.\n"
            "A brand new single partition will be created covering 100% of the drive."
        )
        ctk.CTkLabel(
            danger_frame, text=danger_text, font=ctk.CTkFont(size=11),
            text_color="#fca5a5", justify="left", wraplength=380,
        ).grid(row=0, column=1, padx=(0, 12), pady=10, sticky="w")

        # ── Double Confirmation Controls ──────────────────────────────────
        confirm_box = ctk.CTkFrame(self, fg_color="transparent")
        confirm_box.grid(row=4, column=0, sticky="ew", padx=24, pady=(2, 6))
        confirm_box.grid_columnconfigure(1, weight=1)

        # Checkbox
        self.confirm_var = ctk.BooleanVar(value=False)
        self.confirm_check = ctk.CTkCheckBox(
            confirm_box,
            text=f"I understand that ALL partitions and data on Disk {self.disk_id} will be deleted",
            variable=self.confirm_var,
            command=self._check_confirm_state,
            font=ctk.CTkFont(size=11, weight="bold"),
            fg_color=COLORS["red"],
            hover_color="#b91c1c",
            text_color=COLORS["text_secondary"],
        )
        self.confirm_check.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))

        # Typed confirmation: user must type DISK {id}
        ctk.CTkLabel(
            confirm_box, text=f"Type  DISK {self.disk_id}  to confirm:",
            font=ctk.CTkFont(size=11), text_color=COLORS["text_muted"],
        ).grid(row=1, column=0, sticky="w", padx=(0, 8))

        self.confirm_entry = ctk.CTkEntry(
            confirm_box, placeholder_text=f"DISK {self.disk_id}",
            fg_color=COLORS["bg_card"], border_color=COLORS["border"],
            text_color=COLORS["text_primary"], width=160,
        )
        self.confirm_entry.grid(row=1, column=1, sticky="w")
        self.confirm_entry.bind("<KeyRelease>", lambda e: self._check_confirm_state())

        # ── Progress & Status ─────────────────────────────────────────────
        self.progress_bar = ctk.CTkProgressBar(
            self, height=8, corner_radius=4,
            fg_color=COLORS["divider"],
            progress_color=COLORS["accent"],
        )
        self.progress_bar.grid(row=5, column=0, sticky="ew", padx=24, pady=(4, 4))
        self.progress_bar.set(0)

        self.status_label = ctk.CTkLabel(
            self, text="Ready to format disk", font=ctk.CTkFont(size=11),
            text_color=COLORS["text_muted"], anchor="w",
        )
        self.status_label.grid(row=6, column=0, sticky="w", padx=26, pady=(0, 6))

        # ── Action Buttons ────────────────────────────────────────────────
        btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        btn_frame.grid(row=7, column=0, sticky="ew", padx=24, pady=(4, 16))
        btn_frame.grid_columnconfigure((0, 1), weight=1)

        self.cancel_btn = ctk.CTkButton(
            btn_frame, text="Cancel", width=130, height=36,
            corner_radius=8,
            fg_color=COLORS["bg_card"],
            hover_color=COLORS["bg_card_hover"],
            border_width=1, border_color=COLORS["border"],
            text_color=COLORS["text_primary"],
            command=self._on_close,
        )
        self.cancel_btn.grid(row=0, column=0, padx=(0, 8), sticky="e")

        self.wipe_btn = ctk.CTkButton(
            btn_frame, text=f"⚡ Wipe & Format Disk {self.disk_id}", width=210, height=36,
            corner_radius=8,
            fg_color="#b91c1c",
            hover_color="#dc2626",
            font=ctk.CTkFont(size=12, weight="bold"),
            state="disabled",
            command=self._start_disk_format_flow,
        )
        self.wipe_btn.grid(row=0, column=1, padx=(8, 0), sticky="w")

    def _check_confirm_state(self):
        if self._is_formatting:
            return
        expected = f"DISK {self.disk_id}".strip().upper()
        typed = self.confirm_entry.get().strip().upper()
        if self.confirm_var.get() and typed == expected:
            self.wipe_btn.configure(state="normal")
        else:
            self.wipe_btn.configure(state="disabled")

    def _start_disk_format_flow(self):
        if self._is_formatting:
            return

        # Double check with modal
        dialog = ConfirmDialog(
            self,
            title=f"Wipe & Clean Disk {self.disk_id}?",
            message=(
                f"FINAL WARNING:\n\n"
                f"Are you completely sure you want to clean Disk {self.disk_id} ({self.disk_name})?\n\n"
                f"All partitions and files on this physical drive will be permanently erased.\n"
                f"A single fresh volume will be created covering 100% of the drive."
            ),
            confirm_text=f"Wipe Disk {self.disk_id}",
            confirm_color="#b91c1c",
        )
        if not dialog.result:
            return

        self._set_formatting_ui_state(True)
        self.status_label.configure(
            text=f"⏳ Cleaning all partitions and formatting Disk {self.disk_id}... Please wait.",
            text_color=COLORS["accent"],
        )
        self.progress_bar.configure(mode="indeterminate", progress_color=COLORS["accent"])
        self.progress_bar.start()

        style_raw = self.style_menu.get()
        pstyle = "GPT" if "GPT" in style_raw else "MBR"

        fs_raw = self.fs_menu.get()
        if "exFAT" in fs_raw:
            fs = "exFAT"
        elif "FAT32" in fs_raw:
            fs = "FAT32"
        else:
            fs = "NTFS"

        label = self.label_entry.get().strip()
        quick = self.quick_var.get()

        def _worker():
            res = clean_and_format_disk(
                disk_id=self.disk_id,
                partition_style=pstyle,
                file_system=fs,
                label=label,
                quick=quick,
            )
            self.after(0, lambda: self._on_format_finished(res))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_format_finished(self, result: dict):
        self._set_formatting_ui_state(False)
        self.progress_bar.stop()
        self.progress_bar.configure(mode="determinate")

        if result.get("success"):
            self.progress_bar.set(1.0)
            self.progress_bar.configure(progress_color=COLORS["green"])
            self.status_label.configure(
                text=f"✅ {result.get('message', 'Disk successfully formatted.')}",
                text_color=COLORS["green"],
            )
            self.cancel_btn.configure(text="Close", state="normal")
            self.wipe_btn.configure(state="disabled")
            self.confirm_check.configure(state="disabled")
            self.confirm_entry.configure(state="disabled")
            if self.on_success:
                try:
                    self.on_success()
                except Exception:
                    pass
        else:
            self.progress_bar.set(0.0)
            self.progress_bar.configure(progress_color=COLORS["red"])
            err_msg = result.get("error", "Format failed.")
            self.status_label.configure(
                text=f"❌ {err_msg}",
                text_color=COLORS["red"],
            )
            self.cancel_btn.configure(state="normal")
            self._check_confirm_state()

    def _set_formatting_ui_state(self, is_formatting: bool):
        self._is_formatting = is_formatting
        state = "disabled" if is_formatting else "normal"
        self.style_menu.configure(state=state)
        self.fs_menu.configure(state=state)
        self.label_entry.configure(state=state)
        self.quick_check.configure(state=state)
        self.confirm_check.configure(state=state)
        self.confirm_entry.configure(state=state)
        self.cancel_btn.configure(state=state)
        self.wipe_btn.configure(state="disabled")

    def _on_close(self):
        if self._is_formatting:
            return
        self.grab_release()
        self.destroy()


class DataRecoveryDialog(ctk.CTkToplevel):
    """Scan deleted NTFS records and recover selected files in-app."""

    def __init__(self, parent, source_disk: dict):
        super().__init__(parent)
        self.source_disk = source_disk
        self._running = False
        self._cancel_requested = False
        self._cancel_event = threading.Event()
        self._source_options = {}
        self._scan_started_at = None
        self._scan_progress = 0
        self._recovery_candidates = []
        self._preserved_candidates = []
        self._items_by_iid = {}
        self._operation = None

        self.title("Recover Deleted Data")
        self.geometry("780x900")
        self.minsize(720, 780)
        self.resizable(True, True)
        self.configure(fg_color=COLORS["bg_dark"])
        self.transient(parent)
        self.grab_set()

        self._collect_volumes()
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _collect_volumes(self):
        for volume in self.source_disk.get("volumes", []):
            try:
                letter = normalize_drive_letter(volume.get("drive_letter", ""))
            except ValueError:
                continue
            fs = volume.get("file_system") or "Unknown file system"
            label = volume.get("label") or "No label"
            option = f"{letter}  |  {label}  |  {fs}"
            self._source_options[option] = {
                "letter": letter,
                "file_system": volume.get("file_system") or "",
            }

    def _build_ui(self):
        self.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            self, text="Recover deleted or formatted files",
            font=ctk.CTkFont(size=20, weight="bold"),
            text_color=COLORS["text_primary"],
        ).grid(row=0, column=0, sticky="w", padx=24, pady=(20, 4))

        ctk.CTkLabel(
            self, text="Built-in NTFS recovery; no separate recovery tool is required.",
            font=ctk.CTkFont(size=12),
            text_color=COLORS["text_secondary"],
        ).grid(row=1, column=0, sticky="w", padx=24, pady=(0, 12))

        warning = ctk.CTkFrame(
            self, fg_color="#2b2114", corner_radius=8,
            border_width=1, border_color="#8a5a16",
        )
        warning.grid(row=2, column=0, sticky="ew", padx=24, pady=(0, 12))
        ctk.CTkLabel(
            warning,
            text=(
                "Scans deleted entries in the NTFS Master File Table (MFT). Restored files will "
                "be written to the source drive, which can overwrite other recoverable data. "
                "For the best recovery chance, stop using the drive and restore to another disk "
                "if possible. Overwritten data, SSD TRIM, encryption, or damaged MFT records may "
                "prevent recovery."
            ),
            font=ctk.CTkFont(size=11),
            text_color="#f0c674",
            wraplength=680,
            justify="left",
        ).pack(fill="x", padx=12, pady=10)

        self.source_menu = self._add_option(
            row=3,
            label="Source volume",
            options=list(self._source_options) or ["No mounted source volume"],
        )
        self.mode_menu = self._add_option(
            row=4,
            label="Scan filter",
            options=[
                "All deleted NTFS entries",
                "Limit file size (maximum MB)",
                "Scan by file type",
                "Scan by file name",
                "Scan by folder name",
            ],
        )
        self.mode_menu.configure(command=self._update_filter_control)
        self.filter_frame = ctk.CTkFrame(self, fg_color="transparent")
        self.filter_frame.grid(row=5, column=0, sticky="ew", padx=24, pady=5)
        self.filter_frame.grid_columnconfigure(1, weight=1)
        self.filter_label = ctk.CTkLabel(
            self.filter_frame, text="", width=170, anchor="w",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=COLORS["text_secondary"],
        )
        self.filter_label.grid(row=0, column=0, sticky="w", padx=(0, 10))
        self.filter_entry = ctk.CTkEntry(
            self.filter_frame, height=34,
            fg_color=COLORS["bg_card"], text_color=COLORS["text_primary"],
        )
        self.filter_entry.grid(row=0, column=1, sticky="ew")
        self.filter_frame.grid_remove()

        if not self._source_options:
            self.source_menu.configure(state="disabled")

        self.confirm_checkbox = ctk.CTkCheckBox(
            self,
            text="I understand restoring to the source may overwrite other recoverable data.",
            font=ctk.CTkFont(size=11),
            text_color=COLORS["text_secondary"],
            command=self._update_start_state,
        )
        self.confirm_checkbox.grid(row=6, column=0, sticky="w", padx=24, pady=(8, 4))

        self.status_label = ctk.CTkLabel(
            self, text="",
            font=ctk.CTkFont(size=11),
            text_color=COLORS["text_secondary"],
            wraplength=590,
            justify="left",
        )
        self.status_label.grid(row=7, column=0, sticky="w", padx=24, pady=(4, 2))

        self.progress_label = ctk.CTkLabel(
            self, text="MFT records scanned: 0% | ETA: --",
            font=ctk.CTkFont(size=11),
            text_color=COLORS["text_secondary"],
            anchor="w",
        )
        self.progress_label.grid(row=8, column=0, sticky="ew", padx=24, pady=(2, 4))

        self.progress_bar = ctk.CTkProgressBar(
            self, height=10, progress_color=COLORS["accent"],
        )
        self.progress_bar.grid(row=9, column=0, sticky="ew", padx=24, pady=(0, 8))
        self.progress_bar.set(0)

        ctk.CTkLabel(
            self,
            text="Scan results (select files and/or folders to restore)",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=COLORS["text_secondary"],
        ).grid(row=10, column=0, sticky="w", padx=24, pady=(0, 5))

        results_frame = ctk.CTkFrame(
            self, fg_color=COLORS["bg_card"], corner_radius=8,
        )
        results_frame.grid(row=11, column=0, sticky="nsew", padx=24, pady=(0, 10))
        results_frame.grid_rowconfigure(0, weight=1)
        results_frame.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(11, weight=1)

        style = ttk.Style(self)
        style.configure(
            "Recovery.Treeview",
            background=COLORS["bg_card"],
            fieldbackground=COLORS["bg_card"],
            foreground=COLORS["text_primary"],
            rowheight=24,
            borderwidth=0,
        )
        style.configure(
            "Recovery.Treeview.Heading",
            background=COLORS["bg_dark"],
            foreground=COLORS["text_secondary"],
        )
        style.map(
            "Recovery.Treeview",
            background=[("selected", COLORS["accent"])],
            foreground=[("selected", "#0d1117")],
        )
        self.items_tree = ttk.Treeview(
            results_frame,
            columns=("kind", "size"),
            show="tree headings",
            selectmode="extended",
            height=8,
            style="Recovery.Treeview",
        )
        self.items_tree.heading("#0", text="Name", anchor="w")
        self.items_tree.heading("kind", text="Type", anchor="w")
        self.items_tree.heading("size", text="Size", anchor="e")
        self.items_tree.column("#0", minwidth=220, width=420, stretch=True)
        self.items_tree.column("kind", minwidth=75, width=100, stretch=False)
        self.items_tree.column("size", minwidth=90, width=110, anchor="e", stretch=False)
        self.items_tree.grid(row=0, column=0, sticky="nsew")
        tree_scrollbar = ttk.Scrollbar(
            results_frame, orient="vertical", command=self.items_tree.yview,
        )
        tree_scrollbar.grid(row=0, column=1, sticky="ns")
        self.items_tree.configure(yscrollcommand=tree_scrollbar.set)
        self.items_tree.bind("<<TreeviewSelect>>", self._update_start_state)

        self.output_box = ctk.CTkTextbox(
            self, height=75, fg_color=COLORS["bg_card"],
            text_color=COLORS["text_secondary"], font=ctk.CTkFont(size=10),
            wrap="word",
        )
        self.output_box.grid(row=12, column=0, sticky="nsew", padx=24, pady=(0, 10))
        self.output_box.insert("1.0", "NTFS scan summary will appear here.")
        self.output_box.configure(state="disabled")

        buttons = ctk.CTkFrame(self, fg_color="transparent")
        buttons.grid(row=13, column=0, sticky="ew", padx=24, pady=(0, 16))
        buttons.grid_columnconfigure(0, weight=1)

        self.close_button = ctk.CTkButton(
            buttons, text="Close", width=90, height=34, corner_radius=8,
            fg_color=COLORS["bg_card"], hover_color=COLORS["bg_card_hover"],
            border_width=1, border_color=COLORS["border"],
            text_color=COLORS["text_primary"],
            command=self._on_close,
        )
        self.close_button.grid(row=0, column=1, padx=(8, 8))

        self.start_button = ctk.CTkButton(
            buttons, text="Scan Deleted Items", width=155, height=34, corner_radius=8,
            fg_color=COLORS["accent"], hover_color=COLORS["accent_hover"],
            text_color="#0d1117", font=ctk.CTkFont(size=12, weight="bold"),
            command=self._start_recovery,
        )
        self.start_button.grid(row=0, column=2)
        self.restore_button = ctk.CTkButton(
            buttons, text="Restore Selected", width=145, height=34, corner_radius=8,
            fg_color=COLORS["green"], hover_color=COLORS["green"],
            text_color="#0d1117", font=ctk.CTkFont(size=12, weight="bold"),
            command=self._restore_selected,
        )
        self.restore_button.grid(row=0, column=3, padx=(8, 0))
        self._update_start_state()

    def _update_filter_control(self, _choice=None):
        labels = {
            "Limit file size (maximum MB)": ("Maximum file size (MB)", "e.g. 100"),
            "Scan by file type": ("File extension", "e.g. jpg"),
            "Scan by file name": ("File name or pattern", "e.g. report"),
            "Scan by folder name": ("Folder path on source", r"e.g. Users\Name\Documents"),
        }
        selected = self.mode_menu.get()
        if selected in labels:
            label, placeholder = labels[selected]
            self.filter_label.configure(text=label)
            self.filter_entry.configure(placeholder_text=placeholder)
            self.filter_frame.grid()
        else:
            self.filter_entry.delete(0, "end")
            self.filter_frame.grid_remove()

    def _add_option(self, row: int, label: str, options: List[str]):
        frame = ctk.CTkFrame(self, fg_color="transparent")
        frame.grid(row=row, column=0, sticky="ew", padx=24, pady=5)
        frame.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(
            frame, text=label, width=170, anchor="w",
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=COLORS["text_secondary"],
        ).grid(row=0, column=0, sticky="w", padx=(0, 10))
        option = ctk.CTkOptionMenu(
            frame, values=options, height=34,
            fg_color=COLORS["bg_card"], button_color=COLORS["accent"],
            button_hover_color=COLORS["accent_hover"],
            text_color=COLORS["text_primary"],
        )
        option.grid(row=0, column=1, sticky="ew")
        return option

    def _update_start_state(self, _event=None):
        has_source = bool(self._source_options)
        confirmed = bool(self.confirm_checkbox.get())
        state = "normal" if has_source and confirmed and not self._running else "disabled"
        self.start_button.configure(state=state)
        has_selection = bool(self.items_tree.selection()) and bool(self._recovery_candidates)
        restore_state = (
            "normal"
            if has_selection and confirmed and not self._running
            else "disabled"
        )
        self.restore_button.configure(state=restore_state)

    def _populate_recovered_items(self, items):
        self._items_by_iid.clear()
        item_ids_by_path = {}
        for index, item in enumerate(items):
            path = item["relative_path"]
            parent_path = os.path.dirname(path)
            parent_iid = item_ids_by_path.get(os.path.normcase(parent_path), "")
            iid = f"recovered-{index}"
            if item["is_dir"]:
                kind = "Folder"
                size = ""
            else:
                kind = "File"
                size = format_size(item["size_bytes"])
            if item.get("previous_scan"):
                kind += " (previous scan)"
            self.items_tree.insert(
                parent_iid,
                "end",
                iid=iid,
                text=item["name"],
                values=(kind, size),
                open=not parent_iid,
            )
            item_ids_by_path[os.path.normcase(path)] = iid
            self._items_by_iid[iid] = item

    def _start_recovery(self):
        source_option = self._source_options.get(self.source_menu.get())
        if not source_option:
            self.status_label.configure(
                text="Select a valid source volume.",
                text_color=COLORS["red"],
            )
            return

        source_fs = str(source_option.get("file_system", "")).upper()
        if source_fs != "NTFS":
            self.status_label.configure(
                text="The built-in recovery scanner currently supports NTFS volumes only.",
                text_color=COLORS["red"],
            )
            return
        selected_mode = self.mode_menu.get()
        filter_kind = {
            "Limit file size (maximum MB)": "size",
            "Scan by file type": "type",
            "Scan by file name": "name",
            "Scan by folder name": "folder",
        }.get(selected_mode)
        scan_filter = None
        if filter_kind:
            filter_value = self.filter_entry.get().strip()
            if not filter_value:
                self.status_label.configure(
                    text="Enter a value for the selected scan filter.",
                    text_color=COLORS["red"],
                )
                return
            scan_filter = {"kind": filter_kind, "value": filter_value}
        confirmation = ConfirmDialog(
            self,
            title="Scan deleted NTFS files?",
            message=(
                f"Scan the NTFS Master File Table on {source_option['letter']}? This reads the "
                "source without writing to it. Restoring found files later will write to a new "
                f"folder on {source_option['letter']} and may overwrite other recoverable data. "
                "This scan may take a long time."
            ),
            confirm_text="Start Scan",
            confirm_color=COLORS["accent"],
        )
        if not confirmation.result:
            return

        self._running = True
        self._operation = "scan"
        self._cancel_requested = False
        self._cancel_event.clear()
        self._preserved_candidates = []
        for candidate in self._recovery_candidates:
            self._preserved_candidates.append(dict(candidate))
        self._recovery_candidates = []
        self._items_by_iid.clear()
        for item_id in self.items_tree.get_children():
            self.items_tree.delete(item_id)
        self._scan_started_at = time.monotonic()
        self._scan_progress = 0
        self.source_menu.configure(state="disabled")
        self.mode_menu.configure(state="disabled")
        self.filter_entry.configure(state="disabled")
        self.confirm_checkbox.configure(state="disabled")
        self.close_button.configure(text="Cancel Scan")
        self.status_label.configure(
            text="Scanning deleted NTFS records. The source volume is read-only.",
            text_color=COLORS["accent"],
        )
        self.progress_label.configure(
            text="MFT records scanned: 0% | ETA: estimating"
        )
        self.progress_bar.configure(mode="determinate")
        self.progress_bar.set(0)
        self._update_start_state()

        def worker():
            try:
                result = scan_deleted_ntfs_items(
                    source_option["letter"],
                    on_progress=self._on_scan_progress,
                    scan_filter=scan_filter,
                    cancel_event=self._cancel_event,
                )
            except RecoveryError as error:
                self.after(0, lambda error=error: self._on_recovery_error(error))
                return
            self.after(0, lambda result=result: self._on_recovery_finished(result))

        threading.Thread(target=worker, daemon=True).start()

    @staticmethod
    def _format_eta(seconds):
        seconds = max(0, int(seconds))
        hours, remainder = divmod(seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        if hours:
            return f"{hours}h {minutes}m"
        if minutes:
            return f"{minutes}m {seconds}s"
        return f"{seconds}s"

    def _on_scan_progress(self, percent, stage):
        def update():
            self._scan_progress = percent
            self.progress_bar.set(percent / 100)
            eta = "estimating"
            if percent > 0 and self._scan_started_at is not None:
                elapsed = time.monotonic() - self._scan_started_at
                eta = self._format_eta(elapsed * (100 - percent) / percent)
            self.progress_label.configure(
                text=f"{stage}: {percent}% | ETA: {eta}"
            )

        self.after(0, update)

    def _on_recovery_error(self, error: RecoveryError):
        if self._operation == "scan":
            self._recovery_candidates = merge_recovery_candidates(
                self._preserved_candidates, []
            )
            source_option = self._source_options.get(self.source_menu.get())
            tree_items = build_ntfs_result_tree(
                self._recovery_candidates,
                source_option["letter"],
            )
            self._populate_recovered_items(tree_items)
        self._finish_scan()
        self.status_label.configure(text=str(error), text_color=COLORS["red"])
        self._show_output(str(error))

    def _on_recovery_finished(self, result):
        self._recovery_candidates = merge_recovery_candidates(
            self._preserved_candidates, result["items"]
        )
        preserved_count = sum(
            item.get("previous_scan", False)
            for item in self._recovery_candidates
        )
        self._preserved_candidates = []
        self._finish_scan()
        tree_items = build_ntfs_result_tree(self._recovery_candidates, result["source"])
        self._populate_recovered_items(tree_items)
        file_count = sum(not item["is_dir"] for item in self._recovery_candidates)
        folder_count = sum(item["is_dir"] for item in self._recovery_candidates)
        current_file_count = sum(
            not item.get("previous_scan", False)
            for item in self._recovery_candidates
            if not item["is_dir"]
        )
        current_folder_count = sum(
            not item.get("previous_scan", False)
            for item in self._recovery_candidates
            if item["is_dir"]
        )
        self._update_start_state()
        self._show_output(
            f"Scanned {result['records_scanned']:,} of {result['records_total']:,} "
            f"MFT records in {result['elapsed_seconds']:.1f} seconds. "
            f"Current scan found {current_file_count} file(s) and "
            f"{current_folder_count} folder(s); "
            f"skipped {result['unreadable_records']:,} unreadable record(s)."
            + (
                f" Retained {preserved_count} item(s) from the previous scan."
                if preserved_count
                else ""
            )
        )
        if not self._recovery_candidates:
            result_summary = "No recoverable deleted NTFS entries were found."
        else:
            result_summary = (
                f"{file_count} file(s) and {folder_count} folder(s) are listed. "
                + (
                    f"{preserved_count} item(s) are retained from an earlier scan. "
                    if preserved_count
                    else ""
                )
                + "Select a file or folder, then choose Restore Selected."
            )
        if result["cancelled"] or self._cancel_requested:
            self.status_label.configure(
                text=f"Scan canceled. {result_summary}",
                text_color=COLORS["yellow"],
            )
        else:
            self.progress_label.configure(
                text="MFT records scanned: 100% | ETA: 0s"
            )
            self.status_label.configure(
                text=f"NTFS scan complete. {result_summary}",
                text_color=COLORS["green"],
            )

    def _restore_selected(self):
        selected_items = [
            self._items_by_iid[iid]
            for iid in self.items_tree.selection()
            if iid in self._items_by_iid
        ]
        if not selected_items:
            self.status_label.configure(
                text="Select at least one recovered file or folder to restore.",
                text_color=COLORS["yellow"],
            )
            return
        source_option = self._source_options.get(self.source_menu.get())
        if not source_option:
            self.status_label.configure(
                text="Select a valid source volume.",
                text_color=COLORS["red"],
            )
            return
        destination_root = source_option["letter"] + "\\"
        folder_name = time.strftime("DiskinfoBT2_Restored_%Y%m%d_%H%M%S")
        destination_folder = os.path.join(destination_root, folder_name)
        suffix = 1
        while os.path.lexists(destination_folder):
            destination_folder = os.path.join(
                destination_root, f"{folder_name}_{suffix}"
            )
            suffix += 1
        confirmation = ConfirmDialog(
            self,
            title="Restore selected items?",
            message=(
                f"Copy {len(selected_items)} selected item(s) to "
                f"{destination_folder}? This writes to the source drive and may overwrite "
                "other recoverable data."
            ),
            confirm_text="Restore Selected",
            confirm_color=COLORS["green"],
        )
        if not confirmation.result:
            return

        self._running = True
        self._operation = "restore"
        self._scan_started_at = time.monotonic()
        self.progress_bar.set(0)
        self.progress_label.configure(
            text="Restoring selected files: 0% | ETA: estimating"
        )
        self.source_menu.configure(state="disabled")
        self.mode_menu.configure(state="disabled")
        self.filter_entry.configure(state="disabled")
        self.confirm_checkbox.configure(state="disabled")
        self.close_button.configure(text="Restoring...", state="disabled")
        self.status_label.configure(
            text="Reading the selected deleted NTFS records and restoring their data.",
            text_color=COLORS["accent"],
        )
        self._update_start_state()

        def worker():
            try:
                result = recover_selected_ntfs_items(
                    source_option["letter"],
                    selected_items,
                    self._recovery_candidates,
                    destination_folder,
                    on_progress=self._on_scan_progress,
                )
            except RecoveryError as error:
                self.after(0, lambda error=error: self._on_restore_error(error))
                return
            self.after(0, lambda result=result: self._on_restore_finished(result))

        threading.Thread(target=worker, daemon=True).start()

    def _on_restore_error(self, error: RecoveryError):
        self._finish_scan()
        self.status_label.configure(text=str(error), text_color=COLORS["red"])
        self._show_output(str(error))

    def _on_restore_finished(self, result):
        restored_records = {
            tuple(record_key) for record_key in result.get("restored_records", [])
        }
        self._recovery_candidates = [
            item for item in self._recovery_candidates
            if (item["record_number"], item["sequence_number"]) not in restored_records
        ]
        self._finish_scan()
        source_option = self._source_options.get(self.source_menu.get())
        tree_items = build_ntfs_result_tree(
            self._recovery_candidates,
            source_option["letter"],
        )
        self._populate_recovered_items(tree_items)
        if not self._recovery_candidates:
            self.source_menu.configure(
                state="normal" if self._source_options else "disabled"
            )
        self._update_start_state()
        status = (
            f"Restored {result['files_restored']} file(s) and created "
            f"{result['folders_created']} folder(s) in {result['destination']}."
        )
        integrity_issues = result.get("integrity_issues", [])
        if integrity_issues:
            names = ", ".join(issue["name"] for issue in integrity_issues)
            status += (
                f" Integrity check failed for {len(integrity_issues)} image(s): {names}. "
                "These files may be damaged because some source data was overwritten."
            )
            self.status_label.configure(text=status, text_color=COLORS["yellow"])
            self._show_output(
                "\n".join(
                    f"{issue['name']}: {issue['message']}" for issue in integrity_issues
                )
            )
        else:
            self.status_label.configure(text=status, text_color=COLORS["green"])

    def _show_output(self, text: str):
        self.output_box.configure(state="normal")
        self.output_box.delete("1.0", "end")
        self.output_box.insert("1.0", text[-12000:])
        self.output_box.configure(state="disabled")

    def _finish_scan(self):
        self._running = False
        self._operation = None
        self.progress_bar.stop()
        self.close_button.configure(text="Close", state="normal")
        self.source_menu.configure(
            state=(
                "disabled"
                if self._recovery_candidates or not self._source_options
                else "normal"
            )
        )
        self.mode_menu.configure(state="normal")
        self.filter_entry.configure(state="normal")
        self._update_filter_control()
        self.confirm_checkbox.configure(state="normal")
        self._update_start_state()

    def _on_close(self):
        if self._running:
            if self._operation == "restore":
                self.status_label.configure(
                    text="Please wait for the selected items to finish restoring.",
                    text_color=COLORS["yellow"],
                )
                return
            self._cancel_requested = True
            self._cancel_event.set()
            self.close_button.configure(text="Stopping...", state="disabled")
            self.status_label.configure(
                text="Stopping the scan. Already scanned records will remain selectable.",
                text_color=COLORS["yellow"],
            )
            return
        self.grab_release()
        self.destroy()


class VolumeRow(ctk.CTkFrame):
    """A single row in the volumes table with drive details and Format action."""

    def __init__(self, parent, vol: dict, on_format=None, **kwargs):
        super().__init__(parent, fg_color="transparent", height=32, **kwargs)
        self.grid_columnconfigure((0, 1, 2, 3, 4, 5), weight=1)

        dl = vol.get("drive_letter", "")
        label = vol.get("label", "") or "—"
        fs = vol.get("file_system", "") or "—"
        total = vol.get("total_gb", 0)
        free = vol.get("free_gb", 0)
        used = max(0, total - free) if total else 0
        usage_pct = (used / total * 100) if total > 0 else 0

        font = ctk.CTkFont(size=12)
        col_color = COLORS["text_primary"]
        mut_color = COLORS["text_secondary"]

        # 0: Drive letter
        ctk.CTkLabel(
            self, text=dl or "—", font=ctk.CTkFont(size=12, weight="bold"),
            text_color=COLORS["accent"],
        ).grid(row=0, column=0, sticky="w", padx=4)

        # 1: Label
        label_disp = label if len(label) <= 15 else label[:14] + "…"
        ctk.CTkLabel(
            self, text=label_disp, font=font,
            text_color=col_color,
        ).grid(row=0, column=1, sticky="w", padx=4)

        # 2: File system
        ctk.CTkLabel(
            self, text=fs, font=font,
            text_color=mut_color,
        ).grid(row=0, column=2, sticky="w", padx=4)

        # 3: Size
        size_text = f"{total:.1f} GB" if total else (
            f"{vol.get('size_gb', 0):.1f} GB" if vol.get("size_gb") else "—"
        )
        ctk.CTkLabel(
            self, text=size_text, font=font,
            text_color=col_color,
        ).grid(row=0, column=3, sticky="w", padx=4)

        # 4: Free / Usage bar
        usage_frame = ctk.CTkFrame(self, fg_color="transparent")
        usage_frame.grid(row=0, column=4, sticky="ew", padx=4)

        if total > 0:
            free_text = f"{free:.1f} GB free ({usage_pct:.0f}% used)"
            bar_color = COLORS["green"] if usage_pct < 80 else (
                COLORS["yellow"] if usage_pct < 90 else COLORS["red"]
            )
            bar = ctk.CTkProgressBar(
                usage_frame, height=8, corner_radius=4,
                progress_color=bar_color, fg_color=COLORS["divider"],
                width=100,
            )
            bar.pack(side="left", padx=(0, 6))
            bar.set(usage_pct / 100)
            ctk.CTkLabel(
                usage_frame, text=free_text, font=ctk.CTkFont(size=11),
                text_color=mut_color,
            ).pack(side="left")
        else:
            ctk.CTkLabel(
                usage_frame, text="—", font=font,
                text_color=mut_color,
            ).pack(side="left")

        # 5: Action (Format or System Lock)
        is_boot = vol.get("is_boot", False)
        is_system = vol.get("is_system", False)
        letter_clean = dl.replace(":", "").strip().upper()
        if is_boot or is_system or letter_clean == "C" or is_system_drive(letter_clean):
            ctk.CTkLabel(
                self, text="🔒 System",
                font=ctk.CTkFont(size=11, weight="bold"),
                text_color=COLORS["text_muted"],
            ).grid(row=0, column=5, sticky="w", padx=4)
        else:
            ctk.CTkButton(
                self, text="⚡ Format",
                width=72, height=24,
                corner_radius=6,
                fg_color="#7f1d1d",
                hover_color="#991b1b",
                border_width=1,
                border_color="#b91c1c",
                text_color="#fca5a5",
                font=ctk.CTkFont(size=11, weight="bold"),
                command=lambda: on_format(vol) if on_format else None,
            ).grid(row=0, column=5, sticky="w", padx=4)


class DiskListButton(ctk.CTkFrame):
    """A clickable disk entry in the sidebar."""

    def __init__(self, parent, disk: dict, index: int, is_selected: bool,
                 on_click, **kwargs):
        bg = COLORS["selected"] if is_selected else COLORS["bg_sidebar"]
        border_c = COLORS["accent"] if is_selected else COLORS["border"]
        super().__init__(
            parent,
            fg_color=bg,
            corner_radius=10,
            border_width=1 if is_selected else 0,
            border_color=border_c,
            cursor="hand2",
            **kwargs,
        )
        self.grid_columnconfigure(1, weight=1)
        self._on_click = on_click
        self._index = index

        icon = get_disk_icon(disk)
        name = disk.get("name", "Unknown Disk")
        cap = disk.get("capacity_display", "N/A")
        stype = disk.get("storage_type", "")
        bus = disk.get("bus_type", "")
        health = disk.get("health_pct")

        # Icon
        ctk.CTkLabel(
            self, text=icon, font=ctk.CTkFont(size=24),
            text_color=COLORS["accent"],
        ).grid(row=0, column=0, rowspan=2, padx=(12, 8), pady=10)

        # Name
        name_short = name if len(name) <= 28 else name[:26] + "…"
        ctk.CTkLabel(
            self, text=f"Disk {disk.get('device_id', index)}  •  {name_short}",
            font=ctk.CTkFont(size=13, weight="bold"),
            text_color=COLORS["text_primary"],
            anchor="w",
        ).grid(row=0, column=1, sticky="w", padx=(0, 10), pady=(10, 0))

        # Sub info
        parts = [cap]
        if stype and stype != "Unspecified":
            parts.append(stype)
        if bus and bus not in ("Unknown", stype):
            parts.append(bus)
        sub_text = "  •  ".join(parts)

        sub_frame = ctk.CTkFrame(self, fg_color="transparent")
        sub_frame.grid(row=1, column=1, sticky="w", padx=(0, 10), pady=(0, 10))
        ctk.CTkLabel(
            sub_frame, text=sub_text,
            font=ctk.CTkFont(size=11),
            text_color=COLORS["text_secondary"],
        ).pack(side="left")

        # Health indicator
        health_status = disk.get("health_status", "")
        if health is not None or health_status:
            dot_color = health_color(health, health_status)
            ctk.CTkLabel(
                sub_frame, text="●",
                font=ctk.CTkFont(size=10),
                text_color=dot_color,
            ).pack(side="left", padx=(8, 0))
            ctk.CTkLabel(
                sub_frame, text=f"{health}%" if health is not None else health_status,
                font=ctk.CTkFont(size=11),
                text_color=dot_color,
            ).pack(side="left", padx=(2, 0))

        # Click binding
        self.bind("<Button-1>", self._handle_click)
        for child in self.winfo_children():
            child.bind("<Button-1>", self._handle_click)
            for grandchild in child.winfo_children():
                grandchild.bind("<Button-1>", self._handle_click)

    def _handle_click(self, event=None):
        self._on_click(self._index)


# ══════════════════════════════════════════════════════════════════════════════
# Main Application
# ══════════════════════════════════════════════════════════════════════════════

class DiskInfoApp(ctk.CTk):
    """Main application window."""

    def __init__(self):
        super().__init__()

        self.title(f"  {APP_NAME}")
        self.geometry(WINDOW_SIZE)
        self.minsize(*MIN_SIZE)
        self.iconbitmap(resource_path(os.path.join("assets", "DiskinfoBT2.ico")))

        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.configure(fg_color=COLORS["bg_dark"])

        self.disks: List[Dict] = []
        self.selected_index: int = 0
        self._loading = False

        self._build_layout()
        self._show_loading()
        self.after(100, self._load_disks_async)

    # ── Layout ────────────────────────────────────────────────────────────

    def _build_layout(self):
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(1, weight=1)

        # ── Header bar ────────────────────────────────────────────────────
        header = ctk.CTkFrame(self, fg_color=COLORS["bg_header"], height=56, corner_radius=0)
        header.grid(row=0, column=0, columnspan=2, sticky="ew")
        header.grid_columnconfigure(1, weight=1)
        header.grid_propagate(False)

        # App title
        title_frame = ctk.CTkFrame(header, fg_color="transparent")
        title_frame.grid(row=0, column=0, sticky="w", padx=20, pady=10)
        ctk.CTkLabel(
            title_frame, text="💠",
            font=ctk.CTkFont(size=22),
        ).pack(side="left", padx=(0, 8))
        ctk.CTkLabel(
            title_frame, text=APP_NAME,
            font=ctk.CTkFont(size=20, weight="bold"),
            text_color=COLORS["text_primary"],
        ).pack(side="left")
        ctk.CTkLabel(
            title_frame, text=f"v{APP_VERSION}",
            font=ctk.CTkFont(size=11),
            text_color=COLORS["text_muted"],
        ).pack(side="left", padx=(8, 0), pady=(4, 0))

        # Admin badge
        if _is_admin():
            ctk.CTkLabel(
                header, text="🛡️ Administrator",
                font=ctk.CTkFont(size=11),
                text_color=COLORS["green"],
            ).grid(row=0, column=1, sticky="e", padx=10)

        # Refresh button
        self.refresh_btn = ctk.CTkButton(
            header, text="🔄  Refresh", width=110, height=34,
            corner_radius=8,
            fg_color=COLORS["accent"],
            hover_color=COLORS["accent_hover"],
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._on_refresh,
        )
        self.refresh_btn.grid(row=0, column=2, padx=20, pady=10)

        # Divider
        ctk.CTkFrame(
            self, fg_color=COLORS["border"], height=1, corner_radius=0
        ).grid(row=0, column=0, columnspan=2, sticky="sew")

        # ── Sidebar ───────────────────────────────────────────────────────
        self.sidebar = ctk.CTkScrollableFrame(
            self,
            fg_color=COLORS["bg_sidebar"],
            width=310,
            corner_radius=0,
            scrollbar_button_color=COLORS["border"],
            scrollbar_button_hover_color=COLORS["text_muted"],
        )
        self.sidebar.grid(row=1, column=0, sticky="nsew")
        self.sidebar.grid_columnconfigure(0, weight=1)

        # Sidebar header
        ctk.CTkLabel(
            self.sidebar, text="DETECTED DISKS",
            font=ctk.CTkFont(size=11, weight="bold"),
            text_color=COLORS["text_muted"],
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(12, 8))

        # ── Detail panel ─────────────────────────────────────────────────
        self.detail_panel = ctk.CTkScrollableFrame(
            self,
            fg_color=COLORS["bg_dark"],
            corner_radius=0,
            scrollbar_button_color=COLORS["border"],
            scrollbar_button_hover_color=COLORS["text_muted"],
        )
        self.detail_panel.grid(row=1, column=1, sticky="nsew", padx=0, pady=0)
        self.detail_panel.grid_columnconfigure(0, weight=1)

    # ── Loading & Data ────────────────────────────────────────────────────

    def _show_loading(self):
        """Display a loading indicator in the detail panel."""
        for w in self.detail_panel.winfo_children():
            w.destroy()

        loading_frame = ctk.CTkFrame(self.detail_panel, fg_color="transparent")
        loading_frame.grid(row=0, column=0, pady=120)

        ctk.CTkLabel(
            loading_frame, text="⏳",
            font=ctk.CTkFont(size=48),
        ).pack(pady=(0, 12))
        self._loading_label = ctk.CTkLabel(
            loading_frame, text="Scanning disks...",
            font=ctk.CTkFont(size=16),
            text_color=COLORS["text_secondary"],
        )
        self._loading_label.pack()
        ctk.CTkLabel(
            loading_frame,
            text="Reading S.M.A.R.T. data (requires Administrator)",
            font=ctk.CTkFont(size=12),
            text_color=COLORS["text_muted"],
        ).pack(pady=(4, 0))

    def _load_disks_async(self):
        """Load disk data in a background thread."""
        if self._loading:
            return
        self._loading = True
        self.refresh_btn.configure(state="disabled", text="⏳  Scanning...")

        def _worker():
            try:
                data = collect_all_disk_data()
            except Exception as e:
                data = []
                print(f"Error collecting disk data: {e}")
            self.after(0, lambda: self._on_data_loaded(data))

        threading.Thread(target=_worker, daemon=True).start()

    def _on_data_loaded(self, data: list):
        """Called on the main thread when data is ready."""
        self._loading = False
        self.refresh_btn.configure(state="normal", text="🔄  Refresh")
        self.disks = data

        if not data:
            self._show_no_disks()
            return

        self.selected_index = 0
        self._populate_sidebar()
        self._show_disk_detail(self.disks[0])

    def _show_no_disks(self):
        """Show message when no disks are found."""
        for w in self.detail_panel.winfo_children():
            w.destroy()

        frame = ctk.CTkFrame(self.detail_panel, fg_color="transparent")
        frame.grid(row=0, column=0, pady=120)
        ctk.CTkLabel(frame, text="⚠️", font=ctk.CTkFont(size=48)).pack(pady=(0, 12))
        ctk.CTkLabel(
            frame, text="No disks detected",
            font=ctk.CTkFont(size=18, weight="bold"),
            text_color=COLORS["text_primary"],
        ).pack()
        ctk.CTkLabel(
            frame,
            text="Make sure the app is running as Administrator.\nTry clicking Refresh.",
            font=ctk.CTkFont(size=13),
            text_color=COLORS["text_secondary"],
            justify="center",
        ).pack(pady=(8, 0))

    def _on_refresh(self):
        self._show_loading()
        # Clear sidebar
        for w in list(self.sidebar.winfo_children()):
            if isinstance(w, DiskListButton):
                w.destroy()
        self.after(200, self._load_disks_async)

    # ── Sidebar ───────────────────────────────────────────────────────────

    def _populate_sidebar(self):
        """Fill the sidebar with disk buttons."""
        # Remove old buttons
        for w in list(self.sidebar.winfo_children()):
            if isinstance(w, DiskListButton):
                w.destroy()

        for i, disk in enumerate(self.disks):
            btn = DiskListButton(
                self.sidebar, disk, i,
                is_selected=(i == self.selected_index),
                on_click=self._select_disk,
            )
            btn.grid(row=i + 1, column=0, sticky="ew", padx=10, pady=(0, 6))

        # Disk count
        count_text = f"{len(self.disks)} disk{'s' if len(self.disks) != 1 else ''} detected"
        ctk.CTkLabel(
            self.sidebar, text=count_text,
            font=ctk.CTkFont(size=11),
            text_color=COLORS["text_muted"],
        ).grid(row=len(self.disks) + 2, column=0, pady=(8, 12))

    def _select_disk(self, index: int):
        """Handle disk selection from sidebar."""
        if index == self.selected_index and self.disks:
            return
        self.selected_index = index
        self._populate_sidebar()
        if index < len(self.disks):
            self._show_disk_detail(self.disks[index])

    # ── Detail Panel ──────────────────────────────────────────────────────

    def _show_disk_detail(self, disk: dict):
        """Populate the detail panel with information about the selected disk."""
        for w in self.detail_panel.winfo_children():
            w.destroy()

        self.detail_panel.grid_columnconfigure(0, weight=1)

        row = 0

        # ── Disk Header ──────────────────────────────────────────────────
        header_frame = ctk.CTkFrame(self.detail_panel, fg_color="transparent")
        header_frame.grid(row=row, column=0, sticky="ew", padx=24, pady=(20, 4))
        header_frame.grid_columnconfigure(1, weight=1)
        row += 1

        icon = get_disk_icon(disk)
        ctk.CTkLabel(
            header_frame, text=icon,
            font=ctk.CTkFont(size=36),
        ).grid(row=0, column=0, rowspan=2, padx=(0, 14))

        ctk.CTkLabel(
            header_frame,
            text=disk.get("model", "Unknown Disk"),
            font=ctk.CTkFont(size=22, weight="bold"),
            text_color=COLORS["text_primary"],
            anchor="w",
        ).grid(row=0, column=1, sticky="w")

        sub = f"Disk {disk.get('device_id', '?')}  •  {disk.get('bus_type', '')}  •  {disk.get('capacity_display', '')}"
        ctk.CTkLabel(
            header_frame, text=sub,
            font=ctk.CTkFont(size=13),
            text_color=COLORS["text_secondary"],
            anchor="w",
        ).grid(row=1, column=1, sticky="w")

        # Format Entire Drive button in Header
        dev_id = disk.get("device_id")
        if is_system_disk(dev_id):
            ctk.CTkLabel(
                header_frame, text="🔒 System Disk (Protected)",
                font=ctk.CTkFont(size=12, weight="bold"),
                text_color=COLORS["text_muted"],
            ).grid(row=0, column=2, rowspan=2, padx=(12, 0), sticky="e")
        else:
            ctk.CTkButton(
                header_frame, text="⚡ Format Entire Drive...",
                height=34, corner_radius=8,
                fg_color="#7f1d1d", hover_color="#991b1b",
                border_width=1, border_color="#b91c1c",
                text_color="#fca5a5", font=ctk.CTkFont(size=12, weight="bold"),
                command=lambda d=disk: self._open_format_entire_disk_dialog(d),
            ).grid(row=0, column=2, rowspan=2, padx=(12, 0), sticky="e")

        # Divider
        ctk.CTkFrame(
            self.detail_panel, fg_color=COLORS["border"], height=1
        ).grid(row=row, column=0, sticky="ew", padx=24, pady=(12, 16))
        row += 1

        # ── Info Cards Grid (3 columns) ──────────────────────────────────
        cards_frame = ctk.CTkFrame(self.detail_panel, fg_color="transparent")
        cards_frame.grid(row=row, column=0, sticky="ew", padx=20)
        cards_frame.grid_columnconfigure((0, 1, 2), weight=1, uniform="cards")
        row += 1

        # Card data
        cards_data = [
            {
                "icon": CARD_ICONS["capacity"], "title": "Capacity",
                "value": disk.get("capacity_display", "N/A"),
                "subtitle": f'{disk.get("capacity_gb", 0):.1f} GB raw',
            },
            {
                "icon": CARD_ICONS["brand"], "title": "Brand",
                "value": disk.get("brand", "Unknown"),
                "subtitle": disk.get("model", ""),
            },
            {
                "icon": CARD_ICONS["type"], "title": "Storage Type",
                "value": disk.get("storage_type", "Unknown"),
                "subtitle": f'Interface: {disk.get("bus_type", "Unknown")}',
            },
            {
                "icon": CARD_ICONS["interface"], "title": "Interface",
                "value": disk.get("bus_type", "Unknown"),
                "subtitle": f'Protocol: {disk.get("bus_type", "")}',
            },
            {
                "icon": CARD_ICONS["power_on"], "title": "Power On Time",
                "value": disk.get("power_on_display", "N/A"),
                "subtitle": "",
            },
            {
                "icon": CARD_ICONS["temperature"], "title": "Temperature",
                "value": disk.get("temperature_display", "N/A"),
                "subtitle": "",
                "value_color": (
                    COLORS["red"] if disk.get("temperature") and disk["temperature"] > 60
                    else COLORS["yellow"] if disk.get("temperature") and disk["temperature"] > 45
                    else None
                ),
            },
        ]

        for ci, card in enumerate(cards_data):
            c = InfoCard(
                cards_frame,
                icon=card["icon"],
                title=card["title"],
                value=card["value"],
                subtitle=card.get("subtitle", ""),
                value_color=card.get("value_color"),
            )
            c.grid(
                row=ci // 3, column=ci % 3,
                sticky="nsew", padx=6, pady=6,
            )

        # ── Health Card ───────────────────────────────────────────────────
        spacer = ctk.CTkFrame(self.detail_panel, fg_color="transparent", height=8)
        spacer.grid(row=row, column=0)
        row += 1

        health_card = HealthCard(
            self.detail_panel,
            health_pct=disk.get("health_pct"),
            health_status=disk.get("health_status", "Unknown"),
            wear=disk.get("wear"),
            health_details=disk.get("health_details", ""),
        )
        health_card.grid(row=row, column=0, sticky="ew", padx=26, pady=(0, 6))
        row += 1

        # ── Extra Info (Serial, Firmware, Errors) ─────────────────────────
        extra_frame = ctk.CTkFrame(
            self.detail_panel, fg_color=COLORS["bg_card"],
            corner_radius=12, border_width=1, border_color=COLORS["border"],
        )
        extra_frame.grid(row=row, column=0, sticky="ew", padx=26, pady=6)
        extra_frame.grid_columnconfigure((0, 1, 2), weight=1)
        row += 1

        extras = [
            ("🔑  Serial Number", disk.get("serial", "N/A")),
            ("📋  Firmware", disk.get("firmware", "N/A")),
            ("⚠️  Read / Write Errors",
             f'{disk.get("read_errors", "N/A")} / {disk.get("write_errors", "N/A")}'),
        ]
        for ei, (label, val) in enumerate(extras):
            ctk.CTkLabel(
                extra_frame, text=label,
                font=ctk.CTkFont(size=11, weight="bold"),
                text_color=COLORS["text_secondary"],
            ).grid(row=0, column=ei, sticky="w", padx=16, pady=(12, 2))
            ctk.CTkLabel(
                extra_frame, text=str(val),
                font=ctk.CTkFont(size=13),
                text_color=COLORS["text_primary"],
            ).grid(row=1, column=ei, sticky="w", padx=16, pady=(0, 14))

        # ── Volumes / Partitions ──────────────────────────────────────────
        volumes = disk.get("volumes", [])
        # Filter to volumes that have a drive letter
        named_vols = [v for v in volumes if v.get("drive_letter")]

        if named_vols:
            spacer2 = ctk.CTkFrame(self.detail_panel, fg_color="transparent", height=4)
            spacer2.grid(row=row, column=0)
            row += 1

            vol_frame = ctk.CTkFrame(
                self.detail_panel, fg_color=COLORS["bg_card"],
                corner_radius=12, border_width=1, border_color=COLORS["border"],
            )
            vol_frame.grid(row=row, column=0, sticky="ew", padx=26, pady=(6, 20))
            vol_frame.grid_columnconfigure(0, weight=1)
            row += 1

            # Header with recovery and optional formatting actions
            vol_header = ctk.CTkFrame(vol_frame, fg_color="transparent")
            vol_header.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 4))
            vol_header.grid_columnconfigure(0, weight=1)

            ctk.CTkLabel(
                vol_header, text="📁  VOLUMES & PARTITIONS",
                font=ctk.CTkFont(size=12, weight="bold"),
                text_color=COLORS["text_secondary"],
                anchor="w",
            ).grid(row=0, column=0, sticky="w")

            actions = ctk.CTkFrame(vol_header, fg_color="transparent")
            actions.grid(row=0, column=1, sticky="e")
            ctk.CTkButton(
                actions, text="♻  Recover Deleted Data...",
                width=170, height=26, corner_radius=6,
                fg_color="#17412d", hover_color="#1f5a3c",
                border_width=1, border_color="#2f855a",
                text_color="#9ae6b4", font=ctk.CTkFont(size=11, weight="bold"),
                command=lambda d=disk: self._open_recovery_dialog(d),
            ).pack(side="left", padx=(0, 8))

            # If not a system disk, offer Format Entire Drive
            if not is_system_disk(disk.get("device_id")):
                ctk.CTkButton(
                    actions, text="⚡  Format Entire Drive...",
                    width=165, height=26, corner_radius=6,
                    fg_color="#7f1d1d", hover_color="#991b1b",
                    border_width=1, border_color="#b91c1c",
                    text_color="#fca5a5", font=ctk.CTkFont(size=11, weight="bold"),
                    command=lambda d=disk: self._open_format_entire_disk_dialog(d),
                ).pack(side="left")

            # Column headers
            col_header = ctk.CTkFrame(vol_frame, fg_color="transparent")
            col_header.grid(row=1, column=0, sticky="ew", padx=12, pady=(4, 2))
            col_header.grid_columnconfigure((0, 1, 2, 3, 4, 5), weight=1)
            for ci, h in enumerate(["Drive", "Label", "FS", "Size", "Usage", "Action"]):
                ctk.CTkLabel(
                    col_header, text=h,
                    font=ctk.CTkFont(size=10, weight="bold"),
                    text_color=COLORS["text_muted"],
                ).grid(row=0, column=ci, sticky="w", padx=4)

            ctk.CTkFrame(
                vol_frame, fg_color=COLORS["divider"], height=1
            ).grid(row=2, column=0, sticky="ew", padx=12, pady=2)

            for vi, vol in enumerate(named_vols):
                vr = VolumeRow(
                    vol_frame, vol,
                    on_format=lambda v, d=disk: self._open_format_dialog(v, d),
                )
                vr.grid(row=3 + vi, column=0, sticky="ew", padx=12, pady=2)

            # Bottom padding
            ctk.CTkFrame(vol_frame, fg_color="transparent", height=10).grid(
                row=3 + len(named_vols), column=0
            )

        # Final spacer
        ctk.CTkFrame(self.detail_panel, fg_color="transparent", height=20).grid(
            row=row + 1, column=0
        )

    def _open_format_dialog(self, volume: dict, disk: dict):
        """Open modal dialog to format the selected volume."""
        FormatDialog(self, volume=volume, disk=disk, on_success=self._on_refresh)

    def _open_format_entire_disk_dialog(self, disk: dict):
        """Open modal dialog to clean all partitions and reformat the entire physical disk as a fresh drive."""
        FormatEntireDiskDialog(self, disk=disk, on_success=self._on_refresh)

    def _open_recovery_dialog(self, disk: dict):
        """Open the recovery workflow for the selected physical disk."""
        DataRecoveryDialog(self, source_disk=disk)


# ══════════════════════════════════════════════════════════════════════════════
# Admin Elevation & Entry Point
# ══════════════════════════════════════════════════════════════════════════════

def _is_admin() -> bool:
    """Check if running with administrator privileges."""
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except Exception:
        return False


def _elevate():
    """Re-launch with administrator privileges via UAC."""
    try:
        if getattr(sys, "frozen", False):
            # Compiled executable
            executable = sys.executable
            params = " ".join(sys.argv[1:])
        else:
            # Python script
            executable = sys.executable
            script = os.path.abspath(sys.argv[0])
            params = f'"{script}"'
            if len(sys.argv) > 1:
                params += " " + " ".join(sys.argv[1:])

        ret = ctypes.windll.shell32.ShellExecuteW(None, "runas", executable, params, None, 1)
        if ret > 32:
            sys.exit(0)
    except Exception:
        pass


def main():
    """Application entry point."""
    # Request admin elevation if not already running as admin (unless --dev / --no-elevation is passed)
    is_dev = "--dev" in sys.argv or "--no-elevation" in sys.argv
    if not is_dev and not _is_admin():
        _elevate()
        # If elevation was cancelled or unavailable, continue in standard mode

    app = DiskInfoApp()
    app.mainloop()


if __name__ == "__main__":
    main()

