#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later

from pathlib import Path
import shutil
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from core.disc_image import build_bluray_iso, build_dvd_iso, list_optical_drives


def main() -> None:
    dvd_dir = Path("dvd_album_out/DVD_DISC")
    bd_dir = Path("bd_album_out/BD_DISC")

    if dvd_dir.is_dir():
        print("[*] Empaquetando DVD_DISC -> dvd_test.iso (xorriso -dvd-video)...")
        iso_dvd = build_dvd_iso(dvd_dir, Path("dvd_test.iso"), "KORN_24_96_DVD")
        print(f"    🎉 OK: {iso_dvd} ({iso_dvd.stat().st_size / (1024*1024):.1f} MB)")

    if bd_dir.is_dir():
        print("[*] Empaquetando BD_DISC -> bluray_test.iso (UDF 2.50 Python puro)...")
        iso_bd = build_bluray_iso(bd_dir, Path("bluray_test.iso"), "KORN_24_192_BD")
        print(f"    🎉 OK: {iso_bd} ({iso_bd.stat().st_size / (1024*1024):.1f} MB)")

        if shutil.which("bsdtar"):
            print("\n[*] Estructura UDF 2.50 leída por libarchive (bsdtar):")
            p = subprocess.run(["bsdtar", "-tvf", str(iso_bd)], capture_output=True, text=True)
            for line in p.stdout.splitlines()[:10]:
                print(f"    {line}")

    drives = list_optical_drives()
    print(f"\n[*] Unidades ópticas detectadas en el sistema: {len(drives)}")
    for d in drives:
        print(f"    - Dispositivo: {d.device} | Grabadora: {d.vendor} {d.model}")


if __name__ == "__main__":
    main()
