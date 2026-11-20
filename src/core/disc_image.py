# SPDX-License-Identifier: GPL-3.0-or-later

from pathlib import Path
import re

from .tool_runner import has_tool, run_tool
from .udf250 import build_udf102_iso, build_udf250_iso


def build_dvd_iso(disc_root: Path, iso_out: Path, volume_label: str = "HIRES_DVD_AUDIO") -> Path:
    label = re.sub(r"[^A-Z0-9_]", "_", volume_label.upper())[:30] or "HIRES_DVD_AUDIO"
    iso_out.parent.mkdir(parents=True, exist_ok=True)
    if iso_out.exists():
        iso_out.unlink()

    # genisoimage -dvd-video crea el puente oficial ISO-9660 + UDF 1.02
    if has_tool("genisoimage"):
        proc = run_tool([
            "genisoimage", "-dvd-video",
            "-V", label,
            "-o", str(iso_out),
            str(disc_root),
        ])
        if proc.returncode == 0 and iso_out.is_file():
            return iso_out

    build_udf102_iso(disc_root, iso_out, volume_label=label)
    return iso_out


def build_bluray_iso(disc_root: Path, iso_out: Path, volume_label: str = "HIRES_BR_AUDIO") -> Path:
    label = re.sub(r"[^A-Z0-9_]", "_", volume_label.upper())[:30] or "HIRES_BR_AUDIO"
    iso_out.parent.mkdir(parents=True, exist_ok=True)
    if iso_out.exists():
        iso_out.unlink()
    build_udf250_iso(disc_root, iso_out, volume_label=label)
    return iso_out
